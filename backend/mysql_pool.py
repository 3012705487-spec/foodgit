"""Small lazy, bounded pool: one exclusive connection per transaction."""
from contextlib import contextmanager, suppress
from queue import Empty, Queue
from threading import Lock

import pymysql

from .concurrency import ServiceBusy


class MySQLPool:
    def __init__(self, connect, size, timeout):
        self._connect = connect
        self._timeout = timeout
        # Each empty token is capacity for one new connection; no eager opening.
        self._slots = Queue(maxsize=size)
        for _ in range(size):
            self._slots.put_nowait(None)
        self._lock = Lock()
        self._closed = False

    @staticmethod
    def _dispose(raw):
        if raw is not None:
            with suppress(Exception):
                raw.close()

    @contextmanager
    def checkout(self):
        try:
            raw = self._slots.get(timeout=self._timeout)
        except Empty:
            raise ServiceBusy("数据库连接繁忙，请稍后重试。") from None
        try:
            with self._lock:
                if self._closed:
                    raise ServiceBusy("数据库服务正在关闭，请稍后重试。")
            if raw is not None:
                try:
                    raw.ping(reconnect=False)
                except (pymysql.MySQLError, OSError):
                    self._dispose(raw)
                    raw = None
            if raw is None:
                raw = self._connect()
            yield raw
        except BaseException:
            # Never return a failed session (possibly with an open transaction).
            self._dispose(raw)
            raw = None
            raise
        finally:
            with self._lock:
                if not self._closed:
                    self._slots.put_nowait(raw)
                else:
                    self._dispose(raw)

    def close(self):
        with self._lock:
            self._closed = True
            while True:
                try:
                    raw = self._slots.get_nowait()
                except Empty:
                    break
                self._dispose(raw)
