import logging
from threading import Lock

from .documents import new_plan


logger = logging.getLogger(__name__)


class PlanService:
    def __init__(self, store, documents):
        self.store = store
        self.documents = documents
        self.lock = Lock()

    def save(self, user_id, result):
        plan = self.store.save_plan(new_plan(user_id, result))
        self.flush()
        return plan

    def flush(self):
        if not self.lock.acquire(blocking=False):
            return
        try:
            for doc in self.store.pending_documents():
                self.documents.save(doc)
                self.store.mark_delivered(doc["id"])
        except Exception:
            # A committed plan stays available while the durable outbox retries.
            logger.warning("Agent 文档同步暂未完成，将自动重试。")
        finally:
            self.lock.release()
