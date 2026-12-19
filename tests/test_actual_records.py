"""Regression coverage for actual intake corrections and explicit unplanned meals."""
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from backend.api import create_app
from backend.config import Settings
from backend.agent import generate_plan
from backend.intents import DietIntent, MealIntent
from backend.intent_client import ParseOutcome
from backend.request_contract import ClauseAnswer
from backend.storage import Store


class ActualMeals(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.client = self.enterContext(TestClient(create_app(
            self.folder, settings=Settings(sql_backend="sqlite", mongo_uri=None, deepseek_api_key="")
        )))
        self.member = self.login("demo", "food-demo")
        self.admin = self.login("user_admin", "food-demo")
        self.today = date.today().isoformat()
        self.yesterday = (date.today() - timedelta(days=1)).isoformat()
        self.store = self.client.app.state.store

    def login(self, username, password):
        response = self.client.post("/api/auth/login", json={"username": username, "password": password})
        self.assertEqual(response.status_code, 200, response.text)
        return {"Authorization": "Bearer " + response.json()["token"]}

    def request(self, method, route, payload=None, status=200, auth=None):
        response = self.client.request(method, route, headers=auth or self.member,
                                       **({"json": payload} if payload is not None else {}))
        self.assertEqual(response.status_code, status, response.text)
        return response.json() if status != 204 else None

    def records(self):
        return self.request("GET", "/api/records")["items"]

    def actual(self, kind, **fields):
        return {"kind": kind, "meal": "breakfast", "eaten_on": self.today, **fields}

    def update(self, record, payload, status=200, auth=None):
        return self.request("PUT", f"/api/records/{record['id']}?source={record['record_source']}",
                            payload, status, auth)

    def test_plan_record_quantity_change_dish_change_and_skipped(self):
        plan = self.request("POST", "/api/plans", {"message": "早餐想吃鸡蛋"}, 201)
        breakfast = next(m for m in plan["meals"] if m["meal"] == "breakfast")
        self.request("POST", "/api/records", {
            "dish_id": breakfast["dish_id"], "meal": "breakfast", "eaten_on": self.today,
            "portions": breakfast["portions"], "plan_id": plan["id"], "plan_meal": "breakfast"
        }, 201)
        original = self.records()[0]
        updated = self.update(original, self.actual("catalog", dish_id=breakfast["dish_id"], grams=original["grams"]/2,
                                                   eaten_on=self.yesterday, meal="lunch"))
        self.assertEqual(updated["id"], original["id"])
        changed = self.records()[0]
        self.assertAlmostEqual(changed["kcal"], original["kcal"]/2)
        self.assertEqual(changed["grams"], original["grams"]/2)
        stats = self.request("GET", "/api/stats")
        self.assertEqual(stats["days"][-1]["meals"]["breakfast"]["entries"], 0)
        self.assertEqual(stats["days"][-2]["meals"]["lunch"]["entries"], 1)
        self.assertAlmostEqual(stats["totals"]["kcal"], round(original["kcal"]/2, 1))
        dish = next(d for d in self.store.dishes()[0] if d["id"] != original["dish_id"])
        self.update(changed, self.actual("catalog", dish_id=dish["id"], grams=dish["grams"]))
        changed = self.records()[0]
        self.assertEqual(changed["dish_name"], dish["name"])
        self.assertAlmostEqual(changed["kcal"], dish["kcal"])
        skipped = self.update(changed, self.actual("skipped"))
        self.assertEqual(skipped["record_source"], "manual")
        self.assertEqual(self.records()[0]["record_kind"], "skipped")
        stats = self.request("GET", "/api/stats")
        self.assertEqual(stats["totals"]["kcal"], 0)
        self.assertTrue(stats["days"][-1]["meals"]["breakfast"]["skipped"])
        self.assertEqual(self.request("GET", "/api/plans/" + plan["id"])["meals"], plan["meals"])
        self.request("DELETE", f"/api/records/{skipped['id']}?source=manual", status=204)
        self.assertEqual(self.records(), [])

    def test_custom_unknowns_edit_and_convert(self):
        created = self.request("POST", "/api/records/actual",
            self.actual("custom", name="米饭和番茄炒蛋", amount_note="一碗和半份"), 201)
        row = self.records()[0]
        self.assertIsNone(row["kcal"])
        self.assertIsNone(row["grams"])
        self.assertEqual(row["dish_name"], "米饭和番茄炒蛋")
        stats = self.request("GET", "/api/stats")
        self.assertEqual(stats["unknown"]["kcal"], 1)
        self.assertEqual(stats["days"][-1]["meals"]["breakfast"]["unknown"]["kcal"], 1)
        changed = self.update(created, self.actual("custom", name="另一份实际餐食", kcal=200, grams=300,
                              eaten_on=self.yesterday, meal="dinner"))
        self.assertEqual(changed["id"], created["id"])
        self.assertEqual(self.records()[0]["kcal"], 200)
        stats = self.request("GET", "/api/stats")
        self.assertEqual(stats["unknown"]["protein"], 1)
        self.assertEqual(stats["unknown"]["kcal"], 0)
        self.assertEqual(stats["totals"]["kcal"], 200)
        self.assertEqual(stats["days"][-2]["meals"]["dinner"]["entries"], 1)
        dish = self.store.dishes()[0][0]
        self.update(changed, self.actual("catalog", dish_id=dish["id"], grams=dish["grams"]))
        self.assertEqual(len(self.records()), 1)
        stats = self.request("GET", "/api/stats")
        self.assertEqual(stats["unknown"]["protein"], 0)
        self.assertEqual(stats["totals"]["kcal"], round(dish["kcal"], 1))

    def test_skipped_conflicts_and_invalid_data_are_atomic(self):
        first = self.request("POST", "/api/records/actual", self.actual("custom", name="水果"), 201)
        second = self.request("POST", "/api/records/actual", self.actual("custom", name="面包"), 201)
        self.update(first, self.actual("skipped"), 422)
        self.assertEqual(len(self.records()), 2)
        self.request("DELETE", f"/api/records/{second['id']}?source=manual", status=204)
        skipped = self.update(first, self.actual("skipped"))
        self.request("POST", "/api/records/actual", self.actual("custom", name="食物"), 422)
        self.request("POST", "/api/records/actual", self.actual("skipped"), 422)
        self.request("POST", "/api/records/actual", self.actual("custom", name="食物", kcal=-1), 422)
        future = (date.today()+timedelta(days=1)).isoformat()
        self.request("POST", "/api/records/actual", self.actual("custom", name="食物", eaten_on=future), 422)
        self.update(skipped, self.actual("skipped", grams=10), 422)
        self.assertEqual(self.records()[0]["record_kind"], "skipped")
        self.update(skipped, self.actual("custom", name="实际吃了东西"))
        self.assertEqual(self.records()[0]["record_kind"], "custom")
        self.assertEqual(self.request("GET", "/api/stats")["unknown"]["kcal"], 1)

    def test_record_edit_user_isolation(self):
        item = self.request("POST", "/api/records/actual", self.actual("custom", name="仅本人"), 201)
        self.request("POST", "/api/users",
                     {"username":"other", "display_name":"另一用户", "password":"other-password"}, 201, self.admin)
        other = self.login("other", "other-password")
        self.update(item, self.actual("skipped"), 404, other)
        self.request("DELETE", f"/api/records/{item['id']}?source=manual", status=404, auth=other)
        self.update(item, self.actual("skipped"), 403, self.admin)
        self.assertEqual(self.records()[0]["dish_name"], "仅本人")

    def test_explicit_skip_partial_plan_and_persistence(self):
        for message, expected in (("明天早上不想吃饭", ["breakfast"]),
                                  ("不吃午餐，晚餐清淡", ["lunch"]),
                                  ("明早不吃饭", ["breakfast"]),
                                  ("跳过早餐和午餐，晚餐清淡", ["breakfast", "lunch"]),
                                  ("晚饭不用安排", ["dinner"]),
                                  ("早餐和午餐都不吃饭，晚餐清淡", ["breakfast", "lunch"])):
            with self.subTest(message=message):
                plan = self.request("POST", "/api/plans", {"message": message}, 201)
                self.assertEqual(plan["skipped_meals"], expected)
                self.assertEqual(plan["status"], "partial")
                self.assertEqual(len(plan["meals"]), 3-len(expected))
                self.assertFalse(any(m["meal"] in expected for m in plan["meals"]))
                self.assertAlmostEqual(plan["totals"]["kcal"], sum(m["nutrients"]["kcal"] for m in plan["meals"]))
                saved = self.request("GET", "/api/plans/" + plan["id"])
                self.assertEqual(saved["skipped_meals"], expected)
                with self.store.connection() as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) AS n FROM plan_meals WHERE plan_id=?",
                                               (plan["id"],)).fetchone()["n"], 3-len(expected))
                self.assertTrue(any(r["rule"] == "本餐不安排" and r["status"] == "met" for r in plan["review"]))
        self.request("POST", "/api/plans", {"message": "三餐都不吃饭"}, 422)
        self.request("POST", "/api/plans", {"message": "早餐不吃饭，早餐必须吃鸡蛋"}, 422)
        ordinary = self.request("POST", "/api/plans", {"message": "早餐不吃鸡蛋，晚上少吃一点"}, 201)
        self.assertEqual(ordinary["skipped_meals"], [])
        self.assertEqual(len(ordinary["meals"]), 3)

    def test_model_cannot_invent_or_erase_whole_meal_skip(self):
        class FakeModel:
            prompt_version = "fixture"
            def __init__(self, intent):
                self.intent = intent
            def parse(self, message, vocabulary, recipes, clauses):
                return ParseOutcome({1: ClauseAnswer(id=1, status="applied", intent=self.intent)}, 1)
            def explain_plan(self, payload):
                return {"meals": payload["scope_facts"], "review_order": list(payload["verified_review"])}, {"state": "ok"}
        request = {"message": "明天早上不想吃饭", "exclude": [], "vegetarian": False}
        result = generate_plan(self.store, 1, request, client=FakeModel(DietIntent(meals={"breakfast": MealIntent(flavor="清淡")})))
        self.assertEqual(result["skipped_meals"], ["breakfast"])
        self.assertEqual(result["explanation_diagnostics"]["state"], "ok")
        request["message"] = "早餐清淡一些"
        result = generate_plan(self.store, 1, request, client=FakeModel(DietIntent(meals={"breakfast": MealIntent(skip_meal=True)})))
        self.assertEqual(result["skipped_meals"], [])
        self.assertEqual(len(result["meals"]), 3)

    def test_additive_upgrade_keeps_old_catalog_records(self):
        dish = self.store.dishes()[0][0]
        old_id = self.store.log_meal(1, {"dish_id": dish["id"], "meal": "breakfast",
                                      "eaten_on": date.today(), "portions": 1})
        with self.store.connection() as db:
            db.execute("DROP TABLE manual_intake_records")
        self.store.initialize()
        self.assertEqual(self.records()[0]["id"], old_id)
        self.assertEqual(self.records()[0]["record_kind"], "catalog")
        self.assertEqual(len(self.store.dishes()[0]), 300)

if __name__ == "__main__":
    unittest.main()
