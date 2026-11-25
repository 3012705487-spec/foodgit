from dataclasses import dataclass
import os
from pathlib import Path
import re

from dotenv import dotenv_values


ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Settings:
    sql_backend: str = "mysql"
    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_user: str = "food_app"
    mysql_password: str = ""
    mysql_database: str = "food_sequence"
    mongo_uri: str | None = "mongodb://127.0.0.1:27017"
    mongo_database: str = "food_sequence"

    def __post_init__(self):
        if self.sql_backend not in {"mysql", "sqlite"}:
            raise ValueError("FOOD_SQL_BACKEND 只支持 mysql 或 sqlite。")
        if not re.fullmatch(r"[A-Za-z0-9_]{1,64}", self.mysql_database):
            raise ValueError("MySQL 数据库名称只能包含字母、数字和下划线。")

    @classmethod
    def load(cls):
        values = {**dotenv_values(ROOT / ".env"), **os.environ}
        return cls(
            sql_backend=values.get("FOOD_SQL_BACKEND", "mysql"),
            mysql_host=values.get("FOOD_MYSQL_HOST", "127.0.0.1"),
            mysql_port=int(values.get("FOOD_MYSQL_PORT", "3306")),
            mysql_user=values.get("FOOD_MYSQL_USER", "food_app"),
            mysql_password=values.get("FOOD_MYSQL_PASSWORD", ""),
            mysql_database=values.get("FOOD_MYSQL_DATABASE", "food_sequence"),
            mongo_uri=values.get("FOOD_MONGO_URI", "mongodb://127.0.0.1:27017") or None,
            mongo_database=values.get("FOOD_MONGO_DATABASE", "food_sequence"),
        )
