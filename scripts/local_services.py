"""Start the two loopback-only Windows instances owned by this project."""
import os
from pathlib import Path
import socket
import subprocess
import time
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "runtime" / "services"
MYSQL_DATA = BASE / "mysql-data"
MONGO_DATA = BASE / "mongo-data"


def mysql_command():
    exe = Path(os.environ.get("FOOD_MYSQL_BIN", "D:/mysql/bin")) / "mysqld.exe"
    return [str(exe), "--no-defaults", "--basedir=" + exe.parents[1].as_posix(),
            "--datadir=" + MYSQL_DATA.as_posix(), "--log-error=" + (BASE / "mysql.log").as_posix(),
            "--secure-file-priv=NULL", "--innodb-buffer-pool-size=512M",
            "--character-set-server=utf8mb4", "--collation-server=utf8mb4_bin",
            "--explicit_defaults_for_timestamp=1"]


def listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), 0.25):
            return True
    except OSError:
        return False


def start_one(command, port):
    if listening(port):
        return
    with (BASE / f"startup-{port}.log").open("ab") as log:
        proc = subprocess.Popen(command, cwd=BASE, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
    for _ in range(180):
        if proc.poll() is not None:
            raise RuntimeError(f"数据库启动失败，请检查 {BASE} 中的日志，端口 {port}。")
        if listening(port):
            return
        time.sleep(0.25)
    raise TimeoutError(f"等待数据库超时，端口 {port}。")


def start_local(init_file=None):
    if not (MYSQL_DATA / "mysql").is_dir() or not MONGO_DATA.is_dir():
        raise RuntimeError("本地双库未初始化，请先运行 scripts/setup_local_databases.py。")
    mongo = next((BASE / "mongodb").rglob("mongod.exe"), None)
    if not mongo:
        raise FileNotFoundError("runtime/services/mongodb 下缺少 mongod.exe。")
    mysql = mysql_command() + ["--port=3307", "--bind-address=127.0.0.1", "--query-cache-size=0",
                               "--query-cache-type=OFF", "--pid-file=" + (BASE / "mysql.pid").as_posix()]
    if init_file:
        mysql.append("--init-file=" + init_file.as_posix())
    start_one(mysql, 3307)
    start_one([str(mongo), "--dbpath", str(MONGO_DATA), "--bind_ip", "127.0.0.1",
               "--port", "27018", "--auth", "--logpath", str(BASE / "mongo.log"),
               "--logappend", "--wiredTigerCacheSizeGB", "0.5"], 27018)


def start_if_managed():
    values = {**dotenv_values(ROOT / ".env"), **os.environ}
    if values.get("FOOD_MANAGED_DATABASES") == "1":
        start_local()


if __name__ == "__main__":
    start_local()
    print("MySQL 3307 / MongoDB 27018 已监听本机端口。")
