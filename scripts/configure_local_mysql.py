"""Configure only the new project-local MySQL instance initialized on port 3307."""
from pathlib import Path
import secrets
import sys

import pymysql

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.config import ROOT


def main():
    env_path = ROOT / ".env"
    secret_path = ROOT / "runtime" / "services" / "mysql-root.txt"
    if env_path.exists() or secret_path.exists():
        raise SystemExit("本地配置已存在，请直接启动数据库或编辑 .env。")
    password = secrets.token_urlsafe(32)
    root_password = secrets.token_urlsafe(32)
    with pymysql.connect(host="127.0.0.1", port=3307, user="root", autocommit=True) as db:
        with db.cursor() as cursor:
            # Verify this is the new workspace instance, before configuring it.
            cursor.execute("SELECT @@datadir")
            expected = (ROOT / "runtime" / "services" / "mysql-data").resolve()
            if Path(cursor.fetchone()[0]).resolve() != expected:
                raise SystemExit("端口 3307 对应的不是项目数据库，已停止配置。")
            cursor.execute("CREATE DATABASE food_sequence CHARACTER SET utf8mb4 COLLATE utf8mb4_bin")
            cursor.execute("CREATE USER 'food_app'@'127.0.0.1' IDENTIFIED BY %s", (password,))
            cursor.execute("GRANT ALL PRIVILEGES ON food_sequence.* TO 'food_app'@'127.0.0.1'")
            secret_path.write_text(root_password, encoding="utf-8")
            cursor.execute("ALTER USER 'root'@'localhost' IDENTIFIED BY %s", (root_password,))
    env_path.write_text(
        "FOOD_SQL_BACKEND=mysql\nFOOD_MYSQL_HOST=127.0.0.1\nFOOD_MYSQL_PORT=3307\n"
        f"FOOD_MYSQL_USER=food_app\nFOOD_MYSQL_PASSWORD={password}\nFOOD_MYSQL_DATABASE=food_sequence\n"
        "FOOD_MONGO_URI=mongodb://127.0.0.1:27018\nFOOD_MONGO_DATABASE=food_sequence\n",
        encoding="utf-8",
    )
    print("已创建项目数据库和独立账号，连接参数已保存至 .env。")


if __name__ == "__main__":
    main()
