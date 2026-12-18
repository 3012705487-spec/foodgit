"""Bound expensive planning work separately from FastAPI's general I/O threads."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from functools import partial

class ServiceBusy(RuntimeError):
    """A bounded resource is full; clients can retry later."""


class PlanningJobs:
    """Per-process admission control. All bookkeeping runs on one event loop."""

    def __init__(self, workers, queue_size, wait_seconds):
        self.workers = workers
        self.queue_size = queue_size
        self.wait_seconds = wait_seconds
        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="food-plan")
        self._slots = asyncio.Semaphore(workers)
        self.active = 0
        self.waiting = 0
        self._admitted = 0
        self._closing = False

    def stats(self):
        return {"active": self.active, "waiting": self.waiting,
                "max_active": self.workers, "max_waiting": self.queue_size}

    async def run(self, fn, *args, **kwargs):
        if self._closing or self._admitted >= self.workers + self.queue_size:
            raise ServiceBusy("饮食规划请求较多，请稍后重试。")
        self._admitted += 1
        self.waiting += 1
        try:
            # Wait in the event loop, not in a worker thread.
            await asyncio.wait_for(self._slots.acquire(), timeout=self.wait_seconds)
        except BaseException as exc:
            self._admitted -= 1
            if isinstance(exc, TimeoutError):
                raise ServiceBusy("饮食规划排队超时，请稍后重试。") from None
            raise
        finally:
            self.waiting -= 1

        self.active += 1
        if self._closing:
            self._release()
            raise ServiceBusy("饮食规划服务正在关闭，请稍后重试。")
        try:
            future = asyncio.get_running_loop().run_in_executor(
                self._executor, partial(fn, *args, **kwargs)
            )
        except BaseException:
            self._release()
            raise

        # Cancellation of the HTTP caller must not free a slot prematurely:
        # synchronous work may still be executing in the worker thread.
        future.add_done_callback(self._finished)
        return await asyncio.shield(future)

    def _release(self):
        self.active -= 1
        self._admitted -= 1
        self._slots.release()

    def _finished(self, future):
        self._release()
        if not future.cancelled():
            # Retrieve exceptions even if the HTTP caller has disconnected.
            future.exception()

    async def close(self):
        self._closing = True
        await asyncio.to_thread(self._executor.shutdown, wait=True)
