"""Regression cases that exercise model response, compilation, search and review together."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import httpx

from backend.api import create_app
from backend.config import Settings
from backend.planner import plan_meals
from backend.request_contract import request_clauses


def clause(number, **intent):
    return {"id": number, "status": "applied", "intent": intent}


def setUpModule():
    global explanation_patch
    explanation_patch = patch("backend.intent_client.DeepSeekIntentClient.explain_plan",
                              return_value=(None, {"state": "invalid_output", "attempts": 1}))
    explanation_patch.start()


def tearDownModule():
    explanation_patch.stop()


class RequestChain(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.client = self.enterContext(TestClient(create_app(
            Path(folder), settings=Settings(sql_backend="sqlite", deepseek_api_key="fixture-key"),
        )))
        login = self.client.post("/api/auth/login", json={"username": "demo", "password": "food-demo"}).json()
        self.client.headers["Authorization"] = "Bearer " + login["token"]

    def plan(self, text, *answers):
        request = httpx.Request("POST", "https://api.deepseek.com/chat/completions")
        response = httpx.Response(200, request=request, json={
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"clauses": answers})}}],
        })
        with patch("backend.intent_client.DeepSeekIntentClient._post", return_value=response) as post:
            result = self.client.post("/api/plans", json={"message": text})
        return result, post

    def test_scope_and_hard_limits_survive_different_writing_styles(self):
        cases = [
            "晚饭想清淡，能量不超过500大卡，全天忌口花生",
            "晚饭想清淡。热量最多500千卡；全天不吃花生",
            "晚餐的口味希望清淡，500 kcal以内，三顿都别放花生",
        ]
        for text in cases:
            with self.subTest(text=text):
                response, post = self.plan(
                    text, clause(1, meals={"dinner": {"flavor": "清淡"}}),
                    clause(2, meals={"dinner": {"nutrients": {"kcal": {"max": 500}}}}),
                    clause(3, exclude=["花生"]),
                )
                self.assertEqual(post.call_count, 1)
                self.assertEqual(response.status_code, 201, response.text)
                result = response.json()
                self.assertGreater(result["totals"]["kcal"], 500)
                self.assertLessEqual(result["meals"][-1]["nutrients"]["kcal"], 500)
                self.assertNotIn("花生", {i["name"] for meal in result["meals"] for i in meal["ingredients"]})
                self.assertEqual(len(result["intent"]["interpretation_coverage"]), 5 if "三顿都" in text else 3)
                self.assertTrue(all(row["status"] == "met" for row in result["review"] if row["required"]))

    def test_invalid_duplicate_or_missing_model_clause_cannot_drop_allergy(self):
        for second in (
            (),
            ({"id": 2, "status": "applied", "intent": {"made_up_field": False}},),
            (clause(2, prefer=["花生"]), {"id": 2, "status": "context"}),
            ({"id": 2, "status": "context"},),
        ):
            with self.subTest(second=second):
                response, _ = self.plan(
                    "早饭想喝粥，花生过敏", clause(1, meals={"breakfast": {"prefer_dishes": ["粥类"]}}), *second,
                )
                self.assertEqual(response.status_code, 201, response.text)
                result = response.json()
                self.assertIn("花生", result["intent"]["excluded_names"])
                self.assertEqual(result["intent"]["interpretation_coverage"][1]["source"], "local")

        unknown, _ = self.plan(
            "午饭优先清淡，我不能碰紫苏", clause(1, meals={"lunch": {"flavor": "清淡"}}),
        )
        self.assertEqual(unknown.status_code, 422, unknown.text)
        self.assertIn("紫苏", unknown.json()["detail"])

    def test_conflicting_model_scope_is_repaired_for_an_explicit_meal(self):
        response, _ = self.plan(
            "晚餐不超过480大卡，午饭想吃豆腐",
            clause(1, meals={"lunch": {"nutrients": {"kcal": {"max": 480}}}}),
            clause(2, meals={"lunch": {"prefer": ["豆腐"]}}),
        )
        self.assertEqual(response.status_code, 201, response.text)
        plan = response.json()
        self.assertEqual(plan["intent"]["meals"]["lunch"]["nutrients"], {})
        self.assertLessEqual(plan["meals"][-1]["nutrients"]["kcal"], 480)
        self.assertEqual(plan["intent"]["interpreter"], "deepseek_mixed")

    def test_valid_meal_scope_is_not_widened_by_a_local_parse_of_the_continuation(self):
        response, _ = self.plan(
            "晚餐微辣，别放豆腐",
            clause(1, meals={"dinner": {"flavor": "微辣"}}),
            clause(2, meals={"dinner": {"exclude": ["豆腐"]}}),
        )
        self.assertEqual(response.status_code, 201, response.text)
        result = response.json()
        self.assertNotIn("豆腐", result["intent"]["excluded_names"])
        self.assertEqual(result["intent"]["meals"]["dinner"]["excluded_names"], ["豆腐"])
        self.assertNotIn("豆腐", {i["name"] for i in result["meals"][-1]["ingredients"]})

    def test_soft_avoidance_and_approximate_meal_target_are_not_hard_limits(self):
        response, _ = self.plan(
            "尽量不吃鸡蛋，早餐必须有鸡蛋，晚餐大概400千卡",
            clause(1, exclude=["鸡蛋"]),
            clause(2, meals={"breakfast": {"require": ["鸡蛋"]}}),
            clause(3, meals={"dinner": {"nutrients": {"kcal": {"min": 380, "max": 420}}}}),
        )
        self.assertEqual(response.status_code, 201, response.text)
        result = response.json()
        self.assertFalse(result["intent"]["excluded_names"])
        self.assertTrue(any(i["name"] == "鸡蛋" for i in result["meals"][0]["ingredients"]))
        soft_rows = [row for row in result["review"] if not row["required"]]
        self.assertTrue(any(row["rule"] == "尽量少选 鸡蛋" and row["status"] == "unmet" for row in soft_rows))
        self.assertTrue(any("参考目标" in row["rule"] and row["scope"] == "晚餐" for row in soft_rows))
        self.assertEqual(result["intent"]["meals"]["dinner"]["nutrients"], {})

    def test_optional_unknown_is_visible_and_missing_mandatory_data_stops_plan(self):
        optional, _ = self.plan(
            "午餐想吃饭类，最好别太贵",
            clause(1, meals={"lunch": {"prefer_dishes": ["饭类"]}}),
            {"id": 2, "status": "unresolved", "required": False, "reason": "missing_data"},
        )
        self.assertEqual(optional.status_code, 201, optional.text)
        self.assertTrue(any("最好别太贵" in line for line in optional.json()["intent"]["notes"]))
        hard, _ = self.plan("预算一定要在30元以内", clause(1, goal="maintain"))
        self.assertEqual(hard.status_code, 422, hard.text)
        self.assertIn("缺少", hard.json()["detail"])
        self.assertEqual(request_clauses("全天1,800千卡左右，早餐别放蛋、奶"), ["全天1800千卡左右", "早餐别放蛋、奶"])

    def test_optional_unknown_in_same_clause_as_a_requirement_keeps_the_valid_part(self):
        text = "早餐得有鸡蛋最好能便宜点"
        response, _ = self.plan(text, {
            "id": 1, "status": "unresolved", "reason": "missing_data", "required": False,
            "unresolved_text": "最好能便宜点",
            "intent": {"meals": {"breakfast": {"require": ["鸡蛋"]}}},
        })
        self.assertEqual(response.status_code, 201, response.text)
        result = response.json()
        self.assertTrue(any(item["name"] == "鸡蛋" for item in result["meals"][0]["ingredients"]))
        self.assertTrue(any("最好能便宜点" in note for note in result["intent"]["notes"]))
        self.assertEqual(result["intent"]["interpretation_coverage"][0]["status"], "partial")

    def test_unknown_allergen_is_never_substituted_with_a_different_food(self):
        response, _ = self.plan(
            "午餐想来个清淡的，我对芝麻过敏",
            clause(1, meals={"lunch": {"flavor": "清淡"}}), clause(2, exclude=["花生"]),
        )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("芝麻", response.json()["detail"])

    def test_unsupported_day_count_does_not_call_provider(self):
        response, post = self.plan("给我连续三天的食谱")
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("一日三餐", response.json()["detail"])
        post.assert_not_called()

    def test_invalid_planner_result_fails_before_persistence(self):
        def tampered(*args):
            result = plan_meals(*args)
            result["meals"][0]["nutrients"]["kcal"] -= 20
            return result

        with patch("backend.agent.plan_meals", side_effect=tampered):
            response = self.client.post("/api/plans", json={})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("复核失败", response.json()["detail"])
        self.assertEqual(self.client.get("/api/plans").json()["total"], 0)
