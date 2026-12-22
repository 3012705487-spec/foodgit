"""Initialize fresh project-only Windows databases and migrate the local application."""
from contextlib import closing
from datetime import datetime
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile

import pymysql
from pymongo import MongoClient
from dotenv import dotenv_values, set_key
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.local_services import BASE, ROOT, MYSQL_DATA, MONGO_DATA, listening, start_local, mysql_command
from scripts.migrate_to_mysql import migrate
from backend.config import Settings
from backend.documents import MongoDocuments
from backend.mysql import MySQLStore
from backend.plan_service import PlanService

RUNTIME = ROOT / "runtime"
ENV = ROOT / ".env"


def backup():
    folder = RUNTIME / "backups" / datetime.now().strftime("before-dual-%Y%m%d-%H%M%S")
    folder.mkdir(parents=True)
    if ENV.exists():
        shutil.copy2(ENV, folder / ".env")
    src = RUNTIME / "food.sqlite3"
    if src.exists():
        with closing(sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)) as old, \
                closing(sqlite3.connect(folder / src.name)) as copy:
            old.backup(copy)
            if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("SQLite 备份校验失败。")
    for name in ("agent_runs", "plans", "images"):
        if (RUNTIME / name).exists():
            shutil.copytree(RUNTIME / name, folder / name)
    return folder


def provision():
    if any(listening(p) for p in (3307, 27018)) or any(p.exists() for p in
            (MYSQL_DATA, MONGO_DATA, BASE / "mysql-root.txt", BASE / "mongo-admin.txt")):
        raise SystemExit("要求全新实例且端口空闲。已有实例请使用 python run.py。")
    if not next((BASE / "mongodb").rglob("mongod.exe"), None) or not Path(mysql_command()[0]).exists():
        raise SystemExit("请先放置 MongoDB 和 MySQL 的可执行文件。")
    values = {**dotenv_values(ENV), **os.environ}
    if values.get("FOOD_DATA_DIR") or values.get("FOOD_MONGO_URI") or values.get("FOOD_SQL_BACKEND") == "mysql":
        raise SystemExit("检测到已有外部数据源，为避免覆盖配置，请使用空配置或默认路径的本地 SQLite。")
    folder = backup()
    print("备份目录", folder, flush=True)
    sql_admin, mongo_admin, sql_pw, mongo_pw = ("A8_" + secrets.token_hex(24) for _ in range(4))
    for filename, secret in (("mysql-root.txt", sql_admin), ("mongo-admin.txt", mongo_admin)):
        with (BASE / filename).open("x", encoding="utf-8") as f:
            f.write(secret)
    MYSQL_DATA.mkdir()
    MONGO_DATA.mkdir()
    subprocess.run(mysql_command() + ["--initialize"], cwd=BASE, check=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    with tempfile.NamedTemporaryFile("w", dir=BASE, suffix=".sql", delete_on_close=False) as temp:
        temp.write("ALTER USER 'root'@'localhost' IDENTIFIED BY '" + sql_admin + "';\n")
        temp.close()
        start_local(Path(temp.name))
    admin = dict(host="127.0.0.1", port=3307, user="root", password=sql_admin, autocommit=True)
    with pymysql.connect(**admin) as db, db.cursor() as cursor:
        cursor.execute("SELECT @@datadir,@@port")
        path, port = cursor.fetchone()
        if Path(path).resolve() != MYSQL_DATA or port != 3307:
            raise RuntimeError("实例路径或端口不符。")
        cursor.execute("CREATE DATABASE food_sequence CHARACTER SET utf8mb4 COLLATE utf8mb4_bin")
        cursor.execute("CREATE USER 'food_app'@'127.0.0.1' IDENTIFIED BY %s", (sql_pw,))
        cursor.execute("GRANT ALL PRIVILEGES ON food_sequence.* TO 'food_app'@'127.0.0.1'")
    connect = dict(host="127.0.0.1", port=27018, directConnection=True, serverSelectionTimeoutMS=10000)
    with MongoClient(**connect) as c:
        c.admin.command("createUser", "food_local_admin", pwd=mongo_admin, roles=["root"])
    with MongoClient(**connect, username="food_local_admin", password=mongo_admin, authSource="admin") as c:
        if Path(c.admin.command("getCmdLineOpts")["parsed"]["storage"]["dbPath"]).resolve() != MONGO_DATA:
            raise RuntimeError("MongoDB 数据目录不符。")
        c.food_sequence.command("createUser", "food_app", pwd=mongo_pw, roles=["readWrite"])
    uri = f"mongodb://food_app:{mongo_pw}@127.0.0.1:27018/food_sequence?authSource=food_sequence&directConnection=true"
    staged = BASE / "pending.env"
    if ENV.exists():
        shutil.copy2(ENV, staged)
    for key, value in dict(FOOD_MANAGED_DATABASES="1", FOOD_SQL_BACKEND="mysql",
                           FOOD_MYSQL_HOST="127.0.0.1", FOOD_MYSQL_PORT="3307",
                           FOOD_MYSQL_USER="food_app", FOOD_MYSQL_PASSWORD=sql_pw,
                           FOOD_MYSQL_DATABASE="food_sequence", FOOD_MONGO_URI=uri,
                           FOOD_MONGO_DATABASE="food_sequence").items():
        set_key(staged, key, value, quote_mode="never")
    return folder, staged


def import_data(folder, staged):
    values = dotenv_values(staged)
    store = MySQLStore(Settings(mysql_port=3307, mysql_password=values["FOOD_MYSQL_PASSWORD"]))
    docs = MongoDocuments(values["FOOD_MONGO_URI"], "food_sequence")
    try:
        src = folder / "food.sqlite3"
        if src.exists():
            counts = migrate(src, folder / "plans", store)
            with closing(sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)) as old, store.connection() as db:
                sessions = old.execute("SELECT token_hash,user_id,expires FROM sessions "
                                       "WHERE user_id NOT IN (SELECT id FROM users WHERE role='admin')").fetchall()
                if sessions:
                    db.executemany("INSERT INTO sessions(token_hash,user_id,expires) VALUES (?,?,?)", sessions)
                counts["sessions"] = len(sessions)
                # The legacy admin becomes a dish admin. The role migration may also
                # create a separate user administrator and its profile.
                if old.execute("SELECT 1 FROM users WHERE role='admin' LIMIT 1").fetchone():
                    if not old.execute("SELECT 1 FROM users WHERE role='user_admin' LIMIT 1").fetchone():
                        added = db.execute("SELECT COUNT(*) AS n FROM users WHERE role='user_admin'").fetchone()["n"]
                        counts["users"] += added
                        counts["profiles"] += added
                counts["intake_daily_meals"] = old.execute("SELECT COUNT(*) FROM intake_daily_meals").fetchone()[0]
                for table, n in counts.items():
                    if db.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"] != n:
                        raise ValueError(f"导入行数不符 {table}")
            print("迁移核对", counts)
        else:
            store.initialize()
        sync = PlanService(store, docs)
        while store.pending_count():
            before = store.pending_count()
            sync.flush()
            if store.pending_count() >= before:
                raise RuntimeError("待同步文档未减少，请检查服务。")
        from backend.documents import LocalDocuments
        for file in (folder / "agent_runs").glob("*/*.json"):
            doc = LocalDocuments.read(file)
            if store.plan(doc["user_id"], doc["id"]):
                docs.save(doc)
                if docs.get(doc["user_id"], doc["id"]) != doc:
                    raise RuntimeError("执行文档核对失败。")
        print("agent_runs", docs.collection.count_documents({}))
    finally:
        docs.close()
        store.close()
    staged.replace(ENV)
    print("双库切换成功。")


if __name__ == "__main__":
    import_data(*provision())
