"""Import the previous SQLite catalog/records and JSON or MongoDB plans."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config import ROOT, Settings
from backend.documents import LocalDocuments, MongoDocuments
from backend.mysql import MySQLStore
from backend.plan_service import PlanService


TABLES = ("users", "ingredients", "profiles", "profile_exclusions", "dishes", "dish_ingredients", "intake_records")


def migrate(source, plan_root, target, legacy_mongo=None):
    source_uri = source.resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(source_uri, uri=True) as old:
        old.row_factory = sqlite3.Row
        rows_by_table = {table: [dict(row) for row in old.execute(f"SELECT * FROM {table}")] for table in TABLES}
        for table in ("disabled_users", "seed_recipes", "intake_record_weights", "manual_intake_records", "catalog_intake_amounts", "manual_intake_estimates"):
            if old.execute("SELECT 1 FROM sqlite_master WHERE name=? AND type='table'", (table,)).fetchone():
                rows_by_table[table] = [dict(row) for row in old.execute(f"SELECT * FROM {table}")]
        has_plans = old.execute("SELECT 1 FROM sqlite_master WHERE name='plans'").fetchone()
        plans = [json.loads(row["snapshot"]) for row in old.execute("SELECT snapshot FROM plans")] if has_plans else []
    plans.extend(json.loads(path.read_text(encoding="utf-8")) for path in plan_root.glob("*/*.json"))
    if legacy_mongo is not None:
        plans.extend(legacy_mongo.find({}, {"_id": 0}))
    plans_by_id = {plan["id"]: plan for plan in plans}
    split_admins = False
    for user in rows_by_table["users"]:
        if user["role"] == "admin":
            user["role"] = "dish_admin"
            split_admins = True
    target.initialize(seed=False)
    with target.connection() as db:
        # Refuse to merge two independently edited catalogs that may share IDs.
        for table in rows_by_table:
            if db.execute(f"SELECT COUNT(*) AS total FROM {table}").fetchone()["total"]:
                raise RuntimeError("迁移目标必须为空，请使用新的 FOOD_MYSQL_DATABASE。")
        for table, rows in rows_by_table.items():
            if rows:
                columns = list(rows[0])
                fields = ",".join(f"`{name}`" for name in columns)
                placeholders = ",".join("?" for _ in columns)
                db.executemany(f"INSERT INTO {table} ({fields}) VALUES ({placeholders})",
                               [tuple(row[name] for name in columns) for row in rows])
        if split_admins:
            target.finish_admin_split(db)
        target.upgrade(db)
        # Trigger updates rebuild daily statistics while records are imported.
        for plan in plans_by_id.values():
            target.insert_plan(db, plan)
    return {**{table: len(rows) for table, rows in rows_by_table.items()}, "plans": len(plans_by_id)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sqlite", type=Path, default=ROOT / "runtime" / "food.sqlite3")
    parser.add_argument("--plans", type=Path, default=ROOT / "runtime" / "plans")
    parser.add_argument("--legacy-mongo", action="store_true", help="同时导入旧 MongoDB plans 集合")
    args = parser.parse_args()
    settings = Settings.load()
    target = MySQLStore(settings)
    if args.legacy_mongo and not settings.mongo_uri:
        parser.error("--legacy-mongo 需要在 .env 中配置 FOOD_MONGO_URI。")
    data_dir = Path(os.environ.get("FOOD_DATA_DIR", ROOT / "runtime"))
    docs = (MongoDocuments(settings.mongo_uri, settings.mongo_database) if settings.mongo_uri
            else LocalDocuments(data_dir / "agent_runs"))
    try:
        legacy = docs.client[settings.mongo_database]["plans"] if args.legacy_mongo else None
        counts = migrate(args.sqlite, args.plans, target, legacy)
        service = PlanService(target, docs)
        while target.pending_count():
            before = target.pending_count()
            service.flush()
            if target.pending_count() == before:
                raise RuntimeError("关系数据已迁移，执行文档待同步。启动应用后会自动补写。")
        print(json.dumps(counts, ensure_ascii=False))
    finally:
        docs.close()
        target.close()


if __name__ == "__main__":
    main()
