"""Regression tests for mobile date navigation and literal food exclusions."""
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.api import create_app
from backend.config import Settings
from backend.intent_client import ParseOutcome
from backend.request_contract import ClauseAnswer


class MobileUpdate(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.client = self.enterContext(TestClient(create_app(
            Path(folder), settings=Settings(sql_backend="sqlite", deepseek_api_key="", chroma_enabled=False))))
        self.login = self.client.post("/api/auth/login", json={"username": "demo", "password": "food-demo"}).json()
        self.client.headers["Authorization"] = "Bearer " + self.login["token"]
        self.today = date.today()
        self.yesterday = self.today - timedelta(days=1)
        self.store = self.client.app.state.store

    def plan(self, message, status=201):
        result = self.client.post("/api/plans", json={"message": message})
        self.assertEqual(result.status_code, status, result.text)
        return result.json()

    def test_seasoning_exclusions_exact_and_colloquial_without_deepseek(self):
        for request, names in [
            ("不吃葱姜", {"葱", "姜"}),
            ("不想吃葱姜", {"葱", "姜"}),
            ("葱姜都不吃", {"葱", "姜"}),
            ("不要放葱姜蒜", {"葱", "姜", "蒜"}),
            ("别放小葱、生姜和蒜末", {"葱", "姜", "蒜"}),
            ("不可以吃带葱姜的菜品", {"葱", "姜"}),
            ("不要吃含葱姜的菜", {"葱", "姜"}),
            ("禁止添加葱姜", {"葱", "姜"}),
            ("葱姜不可以吃", {"葱", "姜"}),
            ("不吃葱 姜", {"葱", "姜"}),
            ("不吃葱，姜，蒜", {"葱", "姜", "蒜"}),
            ("全天不吃葱姜，午餐想吃牛肉", {"葱", "姜"}),
        ]:
            with self.subTest(request=request):
                result = self.plan(request)
                self.assertTrue(names <= set(result["intent"]["excluded_names"]))
                used = {i["name"] for meal in result["meals"] for i in meal["ingredients"]}
                self.assertFalse(names & used)
                self.assertTrue(any("当前菜库配方未登记" in item for item in result["intent"]["notes"]))

    def test_negative_wording_of_variety_is_not_unknown_food(self):
        for request in ("不要重复", "不要总吃一样的", "不要重复，全天不吃葱姜"):
            with self.subTest(request=request):
                result = self.plan(request)
                if "葱姜" in request:
                    self.assertEqual(set(result["intent"]["excluded_names"]), {"葱", "姜"})
                else:
                    self.assertFalse(result["intent"]["excluded_names"])

    def test_seed_update_is_incremental_and_keeps_original_recipes(self):
        before = self.store.dishes()[0]
        original = {d["id"]: d["ingredients"] for d in before}
        count = len(self.store.ingredients())
        self.store.initialize()
        self.assertEqual(len(before), 300)
        self.assertEqual(len(self.store.ingredients()), count)
        self.assertEqual({d["id"]: d["ingredients"] for d in self.store.dishes()[0]}, original)
        self.assertTrue({"葱", "姜", "蒜", "香菜"} <= {i["name"] for i in self.store.ingredients()})

    def test_unknown_restriction_is_not_silently_downgraded(self):
        for request in ("不吃紫苏", "不想吃紫苏", "晚餐不想吃紫苏", "不吃葱，紫苏", "不要紫苏"):
            with self.subTest(request=request):
                self.assertIn("紫苏", self.plan(request, 422)["detail"])

    def test_per_meal_scope(self):
        result = self.plan("午餐不吃葱姜，晚餐不吃蒜")
        self.assertEqual(result["intent"]["excluded_names"], [])
        self.assertEqual(set(result["intent"]["meals"]["lunch"]["excluded_names"]), {"葱", "姜"})
        self.assertEqual(set(result["intent"]["meals"]["dinner"]["excluded_names"]), {"蒜"})

    def test_mock_online_answer_cannot_reverse_or_narrow_literal_exclusions(self):
        from backend.intent_client import DeepSeekIntentClient
        client = DeepSeekIntentClient("fixture-only")
        self.addCleanup(client.close)
        self.client.app.state.intent_client = client
        # A malformed/missing reply, declared uncertainty, and a wrong meal
        # scope must not stop a fully grounded restriction or unban it.
        for answers in (
                {},
                {1: ClauseAnswer.model_validate({"id": 1, "status": "unresolved", "reason": "ambiguous"})},
                {1: ClauseAnswer.model_validate({"id": 1, "status": "applied",
                                                "intent": {"meals": {"breakfast": {"exclude": ["葱", "姜"]}}}})}):
            with self.subTest(answers=answers), patch.object(client, "parse", return_value=ParseOutcome(answers=answers)), patch.object(client, "explain_plan", return_value=(None, {"state": "ok", "attempts": 0})):
                result = self.plan("不吃葱姜")
                self.assertEqual(set(result["intent"]["excluded_names"]), {"葱", "姜"})
        answers = {
            1: ClauseAnswer.model_validate({"id": 1, "status": "applied", "intent": {"exclude": ["葱"]}}),
            2: ClauseAnswer.model_validate({"id": 2, "status": "applied", "intent": {"prefer": ["姜"]}}),
            3: ClauseAnswer.model_validate({"id": 3, "status": "applied", "intent": {"prefer": ["蒜"]}}),
        }
        with patch.object(client, "parse", return_value=ParseOutcome(answers=answers)), patch.object(client, "explain_plan", return_value=(None, {"state": "ok", "attempts": 0})):
            result = self.plan("不吃葱，姜，蒜")
            self.assertEqual(set(result["intent"]["excluded_names"]), {"葱", "姜", "蒜"})
            self.assertFalse(result["intent"]["prefer"])

    def test_date_filtered_pagination_and_day_stats(self):
        for meal in ("breakfast", "lunch", "dinner"):
            response = self.client.post("/api/records/actual", json={
                "kind": "custom", "eaten_on": self.yesterday.isoformat(), "meal": meal,
                "name": "测试食物", "grams": 100, "kcal": 120, "estimate_missing": False})
            self.assertEqual(response.status_code, 201, response.text)
        dish = self.store.dishes()[0][0]
        response = self.client.post("/api/records", json={
            "dish_id": dish["id"], "meal": "breakfast", "eaten_on": self.yesterday.isoformat(), "portions": 1})
        self.assertEqual(response.status_code, 201, response.text)
        response = self.client.post("/api/records/actual", json={
            "kind": "skipped", "eaten_on": self.today.isoformat(), "meal": "dinner"})
        self.assertEqual(response.status_code, 201, response.text)
        params = {"eaten_on": self.yesterday.isoformat(), "size": 2}
        page1 = self.client.get("/api/records", params=params).json()
        page2 = self.client.get("/api/records", params={**params, "page": 2}).json()
        self.assertEqual(page1["total"], 4)
        self.assertEqual(page2["total"], 4)
        self.assertEqual(len(page1["items"] + page2["items"]), 4)
        self.assertEqual({row["eaten_on"] for row in page1["items"] + page2["items"]}, {self.yesterday.isoformat()})
        self.assertEqual(len({(row["record_source"], row["id"]) for row in page1["items"] + page2["items"]}), 4)
        stats = self.client.get("/api/stats", params={"days": 1, "end": self.yesterday.isoformat()}).json()
        self.assertEqual(stats["records"], 4)
        self.assertEqual(stats["days"][0]["date"], self.yesterday.isoformat())
        self.assertAlmostEqual(stats["totals"]["kcal"], round(360 + dish["kcal"], 1))
        future = (self.today + timedelta(days=1)).isoformat()
        self.assertEqual(self.client.get("/api/records", params={"eaten_on": future}).status_code, 422)
        self.assertEqual(self.client.get("/api/stats", params={"days": 1, "end": future}).status_code, 422)
        # A second member cannot receive the first user's records or day totals.
        self.client.post("/api/auth/register", json={"username": "newmember", "display_name": "测试", "password": "test-pass-123"})
        second = self.client.post("/api/auth/login", json={"username": "newmember", "password": "test-pass-123"}).json()["token"]
        auth = {"Authorization": "Bearer " + second}
        self.assertEqual(self.client.get("/api/records", params=params, headers=auth).json()["total"], 0)
        self.assertEqual(self.client.get("/api/stats", params={"end": self.yesterday.isoformat(), "days": 1}, headers=auth).json()["records"], 0)

if __name__ == "__main__":
    unittest.main()
