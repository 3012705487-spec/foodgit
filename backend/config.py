from dataclasses import dataclass, field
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
    mysql_password: str = field(default="", repr=False)
    mysql_database: str = "food_sequence"
    mongo_uri: str | None = field(default=None, repr=False)
    mongo_database: str = "food_sequence"
    deepseek_api_key: str = field(default="", repr=False)
    chroma_enabled: bool = False
    # All capacities are per server process; choose conservatively on a laptop.
    plan_workers: int = 2
    plan_queue_size: int = 8
    plan_queue_timeout: float = 8.0
    mysql_pool_size: int = 8
    mysql_pool_timeout: float = 3.0

    def __post_init__(self):
        for name, low, high in (
            ("plan_workers", 1, 16), ("plan_queue_size", 0, 100),
            ("plan_queue_timeout", 0.1, 120), ("mysql_pool_size", 1, 64),
            ("mysql_pool_timeout", 0.1, 30),
        ):
            if not low <= getattr(self, name) <= high:
                raise ValueError(f"{name} 必须在 {low} 至 {high} 之间。")
        if self.sql_backend not in {"mysql", "sqlite"}:
            raise ValueError("FOOD_SQL_BACKEND 只支持 mysql 或 sqlite。")
        if not re.fullmatch(r"[A-Za-z0-9_]{1,64}", self.mysql_database):
            raise ValueError("MySQL 数据库名称只能包含字母、数字和下划线。")

    @classmethod
    def load(cls):
        values = {**dotenv_values(ROOT / ".env"), **os.environ}
        mongo_uri = (values.get("FOOD_MONGO_URI") or "").strip()
        if values.get("FOOD_MANAGED_DATABASES") == "1" and (
            values.get("FOOD_SQL_BACKEND", "mysql") != "mysql"
            or mongo_uri.lower() in {"", "none", "null", "off", "false"}
        ):
            raise ValueError("托管双库模式要求同时配置 MySQL 和 MongoDB。")
        return cls(
            sql_backend=values.get("FOOD_SQL_BACKEND", "mysql"),
            mysql_host=values.get("FOOD_MYSQL_HOST", "127.0.0.1"),
            mysql_port=int(values.get("FOOD_MYSQL_PORT", "3306")),
            mysql_user=values.get("FOOD_MYSQL_USER", "food_app"),
            mysql_password=values.get("FOOD_MYSQL_PASSWORD", ""),
            mysql_database=values.get("FOOD_MYSQL_DATABASE", "food_sequence"),
            mongo_uri=None if mongo_uri.lower() in {"", "none", "null", "off", "false"} else mongo_uri,
            mongo_database=values.get("FOOD_MONGO_DATABASE", "food_sequence"),
            deepseek_api_key=(values.get("FOOD_DEEPSEEK_API_KEY") or "").strip(),
            chroma_enabled=values.get("FOOD_CHROMA_ENABLED", "1").lower() not in {"0", "off", "false"},
            plan_workers=int(values.get("FOOD_PLAN_WORKERS", "2")),
            plan_queue_size=int(values.get("FOOD_PLAN_QUEUE_SIZE", "8")),
            plan_queue_timeout=float(values.get("FOOD_PLAN_QUEUE_TIMEOUT", "8")),
            mysql_pool_size=int(values.get("FOOD_MYSQL_POOL_SIZE", "8")),
            mysql_pool_timeout=float(values.get("FOOD_MYSQL_POOL_TIMEOUT", "3")),
        )
