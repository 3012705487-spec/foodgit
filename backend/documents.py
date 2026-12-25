"""Agent execution documents stored separately from relational plan results."""
from datetime import datetime, timezone
import json
from pathlib import Path
from uuid import uuid4


def new_plan(user_id, result):
    return dict(result, id=uuid4().hex, user_id=user_id, created_at=datetime.now(timezone.utc).isoformat())


def agent_document(plan):
    return {
        "id": plan["id"], "plan_id": plan["id"], "user_id": plan["user_id"],
        "created_at": plan["created_at"], "message": plan["request"],
        "intent": plan["intent"], "targets": plan["targets"],
        "tool_calls": plan["tools"], "search": plan["search"],
        "explanation": plan["explanation"], "status": plan["status"],
        "review": plan.get("review", []),
        "explanation_detail": plan.get("explanation_detail"),
        "explanation_diagnostics": plan.get("explanation_diagnostics"),
        **({"replacement": plan["replacement"]} if plan.get("replacement") else {}),
        **({"skipped_meals": plan["skipped_meals"]} if plan.get("skipped_meals") else {}),
        **({"history_adjustment": plan["history_adjustment"], "effective_intent": plan["effective_intent"]}
           if plan.get("history_adjustment") else {}),
    }


class LocalDocuments:
    """Store per-user Agent execution documents on the local filesystem."""
    kind = "local"

    def __init__(self, root: Path):
        self.root = root

    def save(self, doc):
        folder = self.root / str(doc["user_id"])
        folder.mkdir(parents=True, exist_ok=True)
        temp = folder / f"{doc['id']}.{uuid4().hex}.tmp"
        temp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        temp.replace(folder / f"{doc['id']}.json")

    def get(self, user_id, plan_id):
        path = self.root / str(user_id) / f"{plan_id}.json"
        return self.read(path) if path.is_file() else None

    def delete(self, user_id, plan_id):
        (self.root / str(user_id) / f"{plan_id}.json").unlink(missing_ok=True)

    @staticmethod
    def read(path):
        return json.loads(path.read_text(encoding="utf-8"))

    def ping(self):
        return True

    def close(self):
        pass


class MongoDocuments:
    kind = "mongodb"

    def __init__(self, uri, database):
        from pymongo import MongoClient

        self.client = MongoClient(uri, serverSelectionTimeoutMS=2000, connectTimeoutMS=2000, socketTimeoutMS=3000)
        try:
            self.ping()
            self.collection = self.client[database]["agent_runs"]
            self.collection.create_index([("user_id", 1), ("created_at", -1), ("id", -1)])
            self.collection.create_index("id", unique=True)
        except Exception:
            self.client.close()
            raise

    def save(self, doc):
        self.collection.replace_one({"id": doc["id"]}, doc.copy(), upsert=True)

    def get(self, user_id, plan_id):
        return self.collection.find_one({"user_id": user_id, "id": plan_id}, {"_id": 0})

    def delete(self, user_id, plan_id):
        self.collection.delete_one({"user_id": user_id, "id": plan_id})

    def ping(self):
        self.client.admin.command("ping")
        return True

    def close(self):
        self.client.close()
