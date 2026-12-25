"""Check prompt/data/JSON contract, bounded repair, and planner-facing extraction."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from backend.api import create_app
from backend.config import Settings
from backend.request_contract import read_coverage


def reply(content, finish="stop", code=200):
    return httpx.Response(code, request=httpx.Request("POST", "https://api.deepseek.com/chat/completions"),
                          json={"choices": [{"finish_reason": finish, "message": {"content": content}}]})


def setUpModule():
    global explanation_patch
    explanation_patch = patch("backend.intent_client.DeepSeekIntentClient.explain_plan",
                              return_value=(None, {"state": "invalid_output", "attempts": 1}))
    explanation_patch.start()


def tearDownModule():
    explanation_patch.stop()


class StructuredPrompt(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.client = self.enterContext(TestClient(create_app(
            Path(folder), settings=Settings(sql_backend="sqlite", deepseek_api_key="fixture-key")
        )))
        token = self.client.post("/api/auth/login", json={"username": "demo", "password": "food-demo"}).json()["token"]
        self.client.headers["Authorization"] = "Bearer " + token

    def test_actual_vocabulary_schema_and_format_repair(self):
        answer = {"clauses": [
            {"id": 1, "status": "applied", "intent": {"meals": {"breakfast": {"prefer_dishes": ["面条类"]}}}},
            {"id": 2, "status": "applied", "intent": {"meals": {"lunch": {"flavor": "微辣"}}}},
            {"id": 3, "status": "applied", "intent": {"meals": {"dinner": {"portion_size": "smaller"}}}},
        ]}
        with patch("backend.intent_client.DeepSeekIntentClient._post", side_effect=[
            reply("  "), reply(json.dumps(answer, ensure_ascii=False)),
        ]) as post:
            response = self.client.post("/api/plans", json={"message": "早上想来碗面，中午来点带辣味的，晚上少吃些"})
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(post.call_count, 2)
        first, second = [call.kwargs["json"] for call in post.call_args_list]
        self.assertIn("唯一任务", first["messages"][0]["content"])
        self.assertIn("ClauseAnswer", first["messages"][0]["content"])
        context = json.loads(first["messages"][1]["content"])
        self.assertEqual(context["food_aliases"]["西红柿"], ["番茄"])
        self.assertIn("面条类", context["recipe_tags_by_meal"]["breakfast"])
        self.assertIn("格式修复", second["messages"][-1]["content"])
        self.assertEqual(response.json()["intent"]["prompt_version"], "meal-scoped-v5-actual-v6-goal-v7")
        self.assertEqual(response.json()["intent"]["meals"]["lunch"]["flavor"], "微辣")
        self.assertEqual(response.json()["intent"]["meals"]["dinner"]["portion_size"], "smaller")
        self.assertEqual(response.json()["meals"][1]["flavor"], "微辣")

    def test_double_invalid_response_and_throttled_response_fall_back_with_bounded_calls(self):
        for responses, count in (([reply("", "length"), reply("not json")], 2), ([reply("", code=429)], 1)):
            with self.subTest(count=count), patch("backend.intent_client.DeepSeekIntentClient._post", side_effect=responses) as post:
                result = self.client.post("/api/plans", json={"message": "清淡一些"})
                self.assertEqual(result.status_code, 201, result.text)
                self.assertEqual(result.json()["intent"]["interpreter"], "local_fallback")
                self.assertEqual(post.call_count, count)

    def test_missing_meal_continuation_is_repaired_in_its_scope(self):
        text = "晚餐想清淡，热量不超过500大卡，全天不吃花生"
        answer = {"clauses": [
            {"id": 1, "status": "applied", "intent": {"meals": {"dinner": {"flavor": "清淡"}}}},
            {"id": 3, "status": "applied", "intent": {"exclude": ["花生"]}},
        ]}
        for model in (reply(json.dumps(answer)), reply("", code=429)):
            with self.subTest(code=model.status_code), patch(
                "backend.intent_client.DeepSeekIntentClient._post", return_value=model
            ):
                result = self.client.post("/api/plans", json={"message": text})
                self.assertEqual(result.status_code, 201, result.text)
                plan = result.json()
                self.assertEqual(plan["intent"]["nutrients"], {})
                self.assertLessEqual(plan["meals"][-1]["nutrients"]["kcal"], 500)
                self.assertGreater(plan["totals"]["kcal"], 500)
                self.assertIn("花生", plan["intent"]["excluded_names"])

    def test_strict_types_and_duplicate_invalid_clause_are_rejected_individually(self):
        content = json.dumps({"clauses": [
            {"id": 1, "status": "applied", "intent": {"exclude": ["花生"]}},
            {"id": 1, "status": "applied", "intent": {"invented": True}},
            {"id": 2, "status": "applied", "intent": {"flavor": "清淡"}},
            {"id": 3, "status": "applied", "intent": {"no_spicy": "true"}},
        ]})
        self.assertEqual(set(read_coverage(content, 3)), {2})
