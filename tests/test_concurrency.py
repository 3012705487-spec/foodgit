"""Exercise admission, cancellation, pooled transaction lifecycle and HTTP isolation."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from tempfile import TemporaryDirectory
from pathlib import Path
from threading import Event, Lock
from time import monotonic, sleep
import unittest
from unittest.mock import Mock, patch

import httpx
import pymysql
from fastapi.testclient import TestClient

from backend.api import create_app
from backend.concurrency import PlanningJobs, ServiceBusy
from backend.config import Settings
from backend.mysql import MySQLStore
from backend.mysql_pool import MySQLPool


def setUpModule():
    global explanation_patch
    explanation_patch = patch("backend.intent_client.DeepSeekIntentClient.explain_plan",
                              return_value=(None, {"state": "invalid_output", "attempts": 1}))
    explanation_patch.start()


def tearDownModule():
    explanation_patch.stop()


class JobsTests(unittest.IsolatedAsyncioTestCase):
    async def test_queue_timeout_and_cancelled_caller_do_not_free_running_worker(self):
        jobs = PlanningJobs(1, 1, 0.15)
        started, release = Event(), Event()

        def block():
            started.set()
            if not release.wait(5):
                raise RuntimeError("test gate timed out")
            return 42

        task = asyncio.create_task(jobs.run(block))
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 2))
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertEqual(jobs.stats()["active"], 1)
            queued = asyncio.create_task(jobs.run(lambda: 17))
            await asyncio.sleep(0)
            self.assertEqual(jobs.stats()["waiting"], 1)
            with self.assertRaises(ServiceBusy):
                await jobs.run(lambda: 99)
            with self.assertRaisesRegex(ServiceBusy, "排队超时"):
                await queued
            self.assertEqual(jobs.stats()["active"], 1)
            self.assertEqual(jobs.stats()["waiting"], 0)
            release.set()
            self.assertEqual(await jobs.run(lambda: 21), 21)
            self.assertEqual(jobs.stats()["active"], 0)
        finally:
            release.set()
            await jobs.close()

    async def test_cancelled_waiter_returns_admission_capacity(self):
        jobs = PlanningJobs(1, 1, 2)
        started, release = Event(), Event()

        def block():
            started.set()
            release.wait(5)

        active = asyncio.create_task(jobs.run(block))
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 2))
            waiter = asyncio.create_task(jobs.run(lambda: 12))
            await asyncio.sleep(0)
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter
            self.assertEqual(jobs.stats()["waiting"], 0)
            replacement = asyncio.create_task(jobs.run(lambda: 13))
            release.set()
            await active
            self.assertEqual(await replacement, 13)
        finally:
            release.set()
            await jobs.close()


class PoolTests(unittest.TestCase):
    def test_reuse_limit_stale_connections_and_close(self):
        def open_connection():
            return Mock()

        connect = Mock(side_effect=open_connection)
        pool = MySQLPool(connect, 2, 0.05)
        self.addCleanup(pool.close)
        with pool.checkout() as first:
            with pool.checkout() as second:
                self.assertIsNot(first, second)
                with self.assertRaises(ServiceBusy):
                    with pool.checkout():
                        self.fail("exceeded capacity")
        self.assertEqual(connect.call_count, 2)
        with pool.checkout() as raw:
            self.assertIs(raw, second)
            raw.ping.assert_called_once_with(reconnect=False)
            raw.ping.side_effect = pymysql.OperationalError(2006, "stale")
        with pool.checkout() as raw:
            self.assertIs(raw, first)
        with pool.checkout() as new:
            self.assertIsNot(new, second)
            second.close.assert_called_once()
        self.assertEqual(connect.call_count, 3)
        pool.close()
        first.close.assert_called_once()
        new.close.assert_called_once()

    def test_failed_connection_and_transaction_restore_capacity(self):
        raw, replacement = Mock(), Mock()
        with patch.object(MySQLStore, "connect", side_effect=[
            pymysql.OperationalError(2003, "offline"), raw, replacement,
        ]):
            store = MySQLStore(Settings(mysql_pool_size=1, mysql_pool_timeout=0.05 + 0.1))
            try:
                with self.assertRaises(pymysql.OperationalError):
                    with store.connection():
                        pass
                with self.assertRaises(ValueError):
                    with store.connection():
                        raise ValueError("failed transaction")
                raw.rollback.assert_called_once()
                raw.close.assert_called_once()
                raw.commit.assert_not_called()
                with store.connection() as db:
                    self.assertIs(db.connection, replacement)
                replacement.commit.assert_called_once()
                with store.connection() as db:
                    self.assertIs(db.connection, replacement)
                replacement.ping.assert_called_once_with(reconnect=False)
            finally:
                store.close()

    def test_concurrent_checkout_never_shares_a_connection(self):
        pool = MySQLPool(lambda: Mock(), 3, 1)
        guard = Lock()
        in_use = set()
        max_active = 0

        def use(_):
            nonlocal max_active
            with pool.checkout() as raw:
                with guard:
                    self.assertNotIn(id(raw), in_use)
                    in_use.add(id(raw))
                    max_active = max(max_active, len(in_use))
                sleep(0.025)
                with guard:
                    in_use.remove(id(raw))

        try:
            with ThreadPoolExecutor(max_workers=12) as workers:
                list(workers.map(use, range(30)))
            self.assertEqual(max_active, 3)
        finally:
            pool.close()


class ConcurrentHTTP(unittest.TestCase):
    def test_slow_deepseek_does_not_block_other_endpoints_and_overload_recovers(self):
        with TemporaryDirectory() as folder, TestClient(create_app(
            Path(folder), settings=Settings(sql_backend="sqlite", deepseek_api_key="test-key",
                                            plan_workers=2, plan_queue_size=1, plan_queue_timeout=5),
        )) as client:
            token = client.post("/api/auth/login", json={"username": "demo", "password": "food-demo"}).json()["token"]
            headers = {"Authorization": "Bearer " + token}
            gate = Event()
            mock_request = httpx.Request("POST", "https://api.deepseek.com/chat/completions")
            answer = httpx.Response(200, request=mock_request, json={"choices": [{"message": {"content": json.dumps({
                "clauses": [{"id": 1, "status": "applied", "intent": {"flavor": "清淡"}}],
            })}}]})
            lock = Lock()
            running = peak = 0

            def slow_provider(*args, **kwargs):
                nonlocal running, peak
                with lock:
                    running += 1
                    peak = max(peak, running)
                try:
                    if not gate.wait(5):
                        raise RuntimeError("test provider timed out")
                    return answer
                finally:
                    with lock:
                        running -= 1

            def plan():
                return client.post("/api/plans", headers=headers, json={"message": "清淡一些"})

            with patch("backend.intent_client.DeepSeekIntentClient._post", side_effect=slow_provider) as post:
                with ThreadPoolExecutor(max_workers=4) as threads:
                    futures = [threads.submit(plan) for _ in range(3)]
                    try:
                        deadline = monotonic() + 3
                        while monotonic() < deadline:
                            stats = client.get("/api/health").json()["planning_jobs"]
                            if stats["active"] == 2 and stats["waiting"] == 1 and post.call_count == 2:
                                break
                            sleep(0.01)
                        else:
                            self.fail("expected two running jobs and one waiting")
                        # These requests complete while every expensive slot is occupied.
                        self.assertEqual(client.get("/api/dishes", headers=headers).status_code, 200)
                        self.assertEqual(client.get("/api/stats", headers=headers).status_code, 200)
                        busy = plan()
                        self.assertEqual(busy.status_code, 503, busy.text)
                        self.assertEqual(busy.headers["Retry-After"], "3")
                        self.assertEqual(post.call_count, 2)
                    finally:
                        gate.set()
                    responses = [future.result(timeout=10) for future in futures]
                for result in responses:
                    self.assertEqual(result.status_code, 201, result.text)
                self.assertEqual(len({result.json()["id"] for result in responses}), 3)
                self.assertEqual(peak, 2)
                self.assertEqual(client.get("/api/plans", headers=headers).json()["total"], 3)
                self.assertEqual(plan().status_code, 201)
                self.assertEqual(client.get("/api/health").json()["planning_jobs"]["active"], 0)
