"""MySQL connections for the shared, parameterized SQL repository."""
from contextlib import contextmanager
from pathlib import Path

import pymysql

from .storage import Store


class MySQLConnection:
    def __init__(self, connection):
        self.connection = connection
        self.cursors = []

    def execute(self, sql, params=()):
        cursor = self.connection.cursor()
        self.cursors.append(cursor)
        cursor.execute(sql.replace("?", "%s"), params)
        return cursor

    def executemany(self, sql, params):
        rows = list(params)
        if rows:
            cursor = self.connection.cursor()
            self.cursors.append(cursor)
            cursor.executemany(sql.replace("?", "%s"), rows)

    def close(self):
        for cursor in self.cursors:
            cursor.close()


class MySQLStore(Store):
    kind = "mysql"
    integrity_error = pymysql.IntegrityError
    unlimited = 2_147_483_647

    def __init__(self, settings):
        self.settings = settings

    def connect(self):
        conversions = pymysql.converters.conversions.copy()
        conversions[pymysql.constants.FIELD_TYPE.DECIMAL] = float
        conversions[pymysql.constants.FIELD_TYPE.NEWDECIMAL] = float
        return pymysql.connect(
            host=self.settings.mysql_host, port=self.settings.mysql_port,
            user=self.settings.mysql_user, password=self.settings.mysql_password,
            database=self.settings.mysql_database, charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor, autocommit=False,
            connect_timeout=5, read_timeout=10, write_timeout=10,
            client_flag=pymysql.constants.CLIENT.FOUND_ROWS,
            conv=conversions,
        )

    @contextmanager
    def connection(self):
        raw = self.connect()
        db = MySQLConnection(raw)
        try:
            yield db
            raw.commit()
        except Exception:
            raw.rollback()
            raise
        finally:
            db.close()
            raw.close()

    def initialize(self, seed=True):
        with self.connection() as db:
            # Serialize initialization across application processes.
            lock_name = "food-init-" + self.settings.mysql_database[:54]
            locked = db.execute("SELECT GET_LOCK(?, 10) AS acquired", (lock_name,)).fetchone()
            if locked["acquired"] != 1:
                raise RuntimeError("等待数据库初始化锁超时。")
            try:
                schema = Path(__file__).with_name("schema_mysql.sql").read_text(encoding="utf-8")
                for statement in schema.split(";"):
                    if statement.strip():
                        db.execute(statement)
                # 5.7 has no CREATE TRIGGER IF NOT EXISTS. Inspect before creating,
                # keeping existing triggers in place while other requests run.
                existing = {row["TRIGGER_NAME"] for row in db.execute(
                    "SELECT TRIGGER_NAME FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=?",
                    (self.settings.mysql_database,),
                ).fetchall()}
                triggers = Path(__file__).with_name("triggers_mysql.sql").read_text(encoding="utf-8")
                for statement in triggers.split("-- next-trigger"):
                    statement = statement.strip()
                    name = statement.split()[2]
                    if name not in existing:
                        db.execute(statement)
                if seed:
                    self.seed(db)
                db.connection.commit()
            finally:
                db.execute("SELECT RELEASE_LOCK(?)", (lock_name,))
