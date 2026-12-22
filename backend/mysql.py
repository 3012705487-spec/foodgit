"""MySQL connections for the shared, parameterized SQL repository."""
from contextlib import contextmanager, suppress
from pathlib import Path

import pymysql

from .storage import Store
from .mysql_pool import MySQLPool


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
        self.pool = MySQLPool(self.connect, settings.mysql_pool_size, settings.mysql_pool_timeout)

    def close(self):
        self.pool.close()

    def connect(self):
        conversions = pymysql.converters.conversions.copy()
        conversions[pymysql.constants.FIELD_TYPE.DECIMAL] = float
        conversions[pymysql.constants.FIELD_TYPE.NEWDECIMAL] = float
        return pymysql.connect(
            host=self.settings.mysql_host, port=self.settings.mysql_port,
            user=self.settings.mysql_user, password=self.settings.mysql_password,
            database=self.settings.mysql_database, charset="utf8mb4", binary_prefix=True,
            cursorclass=pymysql.cursors.DictCursor, autocommit=False,
            connect_timeout=5, read_timeout=10, write_timeout=10,
            client_flag=pymysql.constants.CLIENT.FOUND_ROWS,
            conv=conversions,
        )

    @contextmanager
    def connection(self):
        with self.pool.checkout() as raw:
            db = MySQLConnection(raw)
            try:
                yield db
                db.close()
                raw.commit()
            except BaseException:
                with suppress(Exception):
                    raw.rollback()
                with suppress(Exception):
                    db.close()
                raise

    def _upgrade_mysql_roles(self, db):
        column = db.execute("SHOW COLUMNS FROM users LIKE 'role'").fetchone()
        if "'admin'" not in column["Type"]:
            return
        # MySQL commits DDL implicitly. Retain the old value until existing
        # rows have been converted so interrupted upgrades can be resumed.
        if "'dish_admin'" not in column["Type"]:
            db.execute("ALTER TABLE users MODIFY role ENUM('member','admin','dish_admin','user_admin') NOT NULL")
        db.execute("UPDATE users SET role='dish_admin' WHERE role='admin'")
        self.finish_admin_split(db)
        db.execute("ALTER TABLE users MODIFY role ENUM('member','dish_admin','user_admin') NOT NULL")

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
                self._upgrade_mysql_roles(db)
                self.upgrade(db)
                if seed:
                    self.seed(db)
                db.connection.commit()
            finally:
                db.execute("SELECT RELEASE_LOCK(?)", (lock_name,))
