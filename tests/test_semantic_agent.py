"""End-to-end semantic grounding, not sentence-specific menu lookup.

The provider replies are controlled fixtures; the real planner/DB/API run throughout.
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from backend.api import create_app
from backend.config import Settings
from backend.planner import semantic_cost


def reply(*clauses, code=200):
    return httpx.Response(code, request=httpx.Request("POST", "https://api.deepseek.com/chat/completions"),
                          json={"choices": [{"finish_reason": "stop",
                                             "message": {"content": json.dumps({"clauses": clauses}, ensure_ascii=False)}}]})


def applied(idx, **intent):
    return {"id": idx, "status": "applied", "intent": intent}


def unresolved(idx, required=True):
    return {"id": idx, "status": "unresolved", "reason": "ambiguous", "required": required}


def setUpModule():
    global explanation_patch
    explanation_patch = patch("backend.intent_client.DeepSeekIntentClient.explain_plan",
                              return_value=(None, {"state": "invalid_output", "attempts": 1}))
    explanation_patch.start()


def tearDownModule():
    explanation_patch.stop()


class SemanticAgent(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.client = self.enterContext(TestClient(create_app(
            Path(folder), settings=Settings(sql_backend="sqlite", deepseek_api_key="fixture-key")
        )))
        token = self.client.post("/api/auth/login", json={"username": "demo", "password": "food-demo"}).json()["token"]
        self.client.headers["Authorization"] = "Bearer " + token
        self.catalog = self.client.app.state.store.dishes()[0]
        self.by_name = {dish["name"]: dish for dish in self.catalog}

    def post(self, text, response, **request):
        with patch("backend.intent_client.DeepSeekIntentClient._post", return_value=response) as provider:
            result = self.client.post("/api/plans", json={"message": text, **request})
        return result, provider

    def test_model_directly_ranks_candidates_for_unseen_open_ended_language(self):
        # Deliberately not a locally recognized phrase or standard nutritional term.
        names = ["冬瓜鸡丝软烩饭", "南瓜豆腐软烩饭", "土豆红扁豆炖软饭"]
        ids = [self.by_name[n]["id"] for n in names]
        text = "中午想来一份像小时候在家里吃的那种踏实的味道"
        result, provider = self.post(text, reply(applied(1, meals={
            "lunch": {"semantic_preferences": [{"label": "家常舒适", "dish_ids": ids}]}
        })))
        self.assertEqual(result.status_code, 201, result.text)
        p = result.json()
        self.assertEqual(provider.call_count, 1)
        self.assertEqual(p["intent"]["interpreter"], "deepseek")
        self.assertIn(p["meals"][1]["dish_id"], ids, p["meals"])
        self.assertEqual(p["intent"]["semantic_preferences"], [])
        group = p["intent"]["meals"]["lunch"]["semantic_preferences"][0]
        self.assertEqual(group["dish_ids"], ids)
        self.assertEqual(group["candidate_meals"], ["lunch"])
        self.assertTrue(any(row["rule"].startswith("语义候选") and row["status"] == "met" for row in p["review"]))
        sent = json.loads(provider.call_args.kwargs["json"]["messages"][1]["content"])
        card = next(c for c in sent["catalog_candidates"] if c["id"] == ids[0])
        self.assertIn("ingredients", card)
        self.assertIn("nutrition", card)
        self.assertIn("软口感", card["tags"])
        self.assertEqual(card["meal"], "lunch")
        self.assertNotIn("profile", sent)

    def test_semantic_retry_keeps_explicit_exclusion(self):
        breakfast = self.by_name["山药南瓜软米粥"]["id"]
        lunch = self.by_name["南瓜豆腐软烩饭"]["id"]
        dinner = self.by_name["鸡腿南瓜泥软饭"]["id"]
        first = reply(unresolved(1), applied(2, exclude=["花生"]))
        second = reply(applied(1, soft_texture=True, light_oil=True, flavor="清淡",
                               semantic_preferences=[{"label": "软和温和", "dish_ids": [breakfast, lunch, dinner]}]),
                       # Retry is not allowed to overwrite the earlier clause.
                       applied(2, prefer=["花生"]))
        with patch("backend.intent_client.DeepSeekIntentClient._post", side_effect=[first, second]) as post:
            result = self.client.post("/api/plans", json={"message": "想吃点对肠胃温和的，花生过敏"})
        self.assertEqual(result.status_code, 201, result.text)
        p = result.json()
        self.assertEqual(post.call_count, 2)
        self.assertEqual(p["intent"]["semantic_diagnostics"]["repair"], "semantic")
        self.assertEqual(p["intent"]["interpreter"], "deepseek")
        self.assertTrue(p["intent"]["soft_texture"])
        self.assertIn("花生", p["intent"]["excluded_names"])
        self.assertNotIn("花生", {i["name"] for meal in p["meals"] for i in meal["ingredients"]})
        self.assertTrue(all(m["soft_texture"] for m in p["meals"]))

    def test_model_cannot_invent_hard_constraints_for_an_ordinary_wish(self):
        ids = [self.by_name[n]["id"] for n in ("山药南瓜软米粥", "南瓜豆腐软烩饭", "鸡腿南瓜泥软饭")]
        response = reply(applied(1, goal="lose", nutrients={"kcal": {"max": 100}},
                                 no_spicy=True, require=["鸡蛋"], exclude=["牛肉"],
                                 semantic_preferences=[{"label": "温和", "dish_ids": ids}]))
        result, _ = self.post("想吃点安稳舒适的饭菜", response)
        self.assertEqual(result.status_code, 201, result.text)
        p = result.json()
        self.assertEqual(p["intent"]["goal"], "maintain")
        self.assertEqual(p["intent"]["nutrients"], {})
        self.assertEqual(p["intent"]["require"], [])
        self.assertEqual(p["intent"]["excluded_names"], [])
        self.assertFalse(p["intent"]["no_spicy"])
        self.assertTrue(p["intent"]["semantic_preferences"])

    def test_filtered_semantic_ids_never_bypass_exclusion_and_scope(self):
        ids = [self.by_name[n]["id"] for n in ("冬瓜鸡丝软烩饭", "山药南瓜软米粥")]
        chicken_id = next(item["id"] for item in self.client.app.state.store.ingredients() if item["name"] == "鸡胸肉")
        response = reply(applied(1, semantic_preferences=[{"label": "想要的味道", "dish_ids": ids + [2147483647]}]))
        result, _ = self.post("中午想来点小时候家里的味道", response, exclude=[chicken_id])
        self.assertEqual(result.status_code, 201, result.text)
        p = result.json()
        self.assertEqual(p["intent"]["semantic_preferences"], [])
        group = p["intent"]["meals"]["lunch"]["semantic_preferences"][0]
        self.assertEqual(group["dish_ids"], [ids[0]])
        self.assertNotIn(chicken_id, {item["id"] for meal in p["meals"] for item in meal["ingredients"]})
        self.assertNotEqual(p["meals"][1]["dish_id"], ids[0])
        self.assertTrue(any(row["rule"].startswith("语义候选") and row["status"] == "unmet" for row in p["review"]))

    def test_failed_online_semantics_degrades_visibly_not_to_false_clarification(self):
        cases = [
            "想吃点对肠胃温和的",
            "想吃些让胃感觉舒服的饭菜",
            "晚上想吃点不费牙的东西",
            "想吃点像小时候的味道",
            "我最近很忙，想吃些家里的味道",
        ]
        for text in cases:
            with self.subTest(text=text):
                response, _ = self.post(text, reply(code=429))
                self.assertEqual(response.status_code, 201, response.text)
                p = response.json()
                self.assertEqual(p["intent"]["interpreter"], "local_fallback")
                self.assertEqual(p["intent"]["semantic_diagnostics"]["http_status"], 429)
                self.assertTrue(p["intent"]["notes"])
                self.assertEqual(len(p["meals"]), 3)
        p = self.post(cases[0], reply(code=402))[0].json()
        self.assertTrue(p["intent"]["soft_texture"])
        self.assertTrue(p["intent"]["light_oil"])
        self.assertTrue(p["intent"]["semantic_preferences"])
        self.assertTrue(all(m["soft_texture"] for m in p["meals"]))
        self.assertIn("粥", p["meals"][0]["name"])

    def test_model_ambiguity_twice_still_produces_ordinary_approximate_plan(self):
        result, provider = self.post("想吃点对肠胃温和的", reply(unresolved(1)))
        self.assertEqual(provider.call_count, 2)
        self.assertEqual(result.status_code, 201, result.text)
        self.assertTrue(result.json()["intent"]["soft_texture"])
        self.assertEqual(result.json()["intent"]["interpretation_coverage"][0]["status"], "inferred")

    def test_hard_unknown_and_explicit_clinical_scope_still_fail(self):
        for message in ("我不能碰紫苏，想吃清淡一些", "想要用于糖尿病治疗的食谱"):
            result, _ = self.post(message, reply(unresolved(1)))
            self.assertEqual(result.status_code, 422, result.text)

    def test_compound_ordinary_preference_and_hard_exclusion(self):
        ids = [self.by_name["山药南瓜软米粥"]["id"], self.by_name["南瓜豆腐软烩饭"]["id"]]
        result, _ = self.post("想吃点温和的同时不吃花生", reply(
            applied(1, semantic_preferences=[{"label": "温和", "dish_ids": ids}], soft_texture=True),
            applied(2, exclude=["花生"]),
        ))
        self.assertEqual(result.status_code, 201, result.text)
        self.assertTrue(result.json()["intent"]["semantic_preferences"])
        self.assertIn("花生", result.json()["intent"]["excluded_names"])
        denied, _ = self.post("不吃芝麻，想吃点温和的", reply(applied(1, exclude=["花生"]),
                                                              applied(2, soft_texture=True)))
        self.assertEqual(denied.status_code, 422, denied.text)
        self.assertIn("芝麻", denied.json()["detail"])

    def test_rank_list_is_not_a_required_filter(self):
        ids = [self.by_name[n]["id"] for n in ("南瓜豆腐软烩饭", "冬瓜鸡丝软烩饭")]
        group = {"dish_ids": ids, "candidate_meals": ["lunch"]}
        first, second = [self.by_name[n] for n in ("南瓜豆腐软烩饭", "冬瓜鸡丝软烩饭")]
        other = next(dish for dish in self.catalog if dish["meal"] == "lunch" and dish["id"] not in ids)
        self.assertLess(semantic_cost(first, [group]), semantic_cost(second, [group]))
        self.assertLess(semantic_cost(second, [group]), semantic_cost(other, [group]))
        self.assertEqual(semantic_cost(self.by_name["山药南瓜软米粥"], [group]), 0)
