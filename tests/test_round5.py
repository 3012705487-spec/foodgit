"""Meal-scoped intent, verified explanations, roles and editable catalog."""
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from backend.api import create_app
from backend.config import Settings
from backend.storage import Store
from backend.intents import expand_meal_scopes
from backend.agent import generate_plan


def response(content):
    return httpx.Response(200, request=httpx.Request("POST", "https://api.deepseek.com/chat/completions"),
                          json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(content)}}]})


class Round5(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.settings = Settings(sql_backend="sqlite", mongo_uri=None)
        self.client = self.enterContext(TestClient(create_app(self.folder, settings=self.settings)))
        self.member = self.login("demo", "food-demo")
        self.admin = self.login("user_admin", "food-demo")
        self.store = self.client.app.state.store
        self.foods = {i["name"]: i["id"] for i in self.store.ingredients()}

    def login(self, username, password):
        result = self.client.post("/api/auth/login", json={"username": username, "password": password})
        self.assertEqual(result.status_code, 200, result.text)
        return {"Authorization": "Bearer " + result.json()["token"]}

    def plan(self, text, **kwargs):
        res = self.client.post("/api/plans", headers=self.member, json={"message": text, **kwargs})
        self.assertEqual(res.status_code, 201, res.text)
        return res.json()

    def assert_food(self, plan, meal, food):
        selected = next(m for m in plan["meals"] if m["meal"] == meal)
        self.assertIn(food, [i["name"] for i in selected["ingredients"]])

    def test_distributive_and_daily_variants(self):
        for phrasing in ("明天我三餐都想吃牛肉", "每餐我都想吃牛肉", "每一餐都想吃牛肉",
                         "早中晚三餐都安排牛肉", "早餐午餐晚餐都想吃牛肉", "我想每顿饭都吃牛肉"):
            with self.subTest(phrasing=phrasing):
                plan = self.plan(phrasing)
                for meal in ("breakfast", "lunch", "dinner"):
                    self.assert_food(plan, meal, "牛肉")
                rows = [r for r in plan["review"] if r["rule"] == "优先安排 牛肉"]
                self.assertEqual({r["scope"] for r in rows}, {"早餐", "午餐", "晚餐"})
                self.assertTrue(all(r["status"] == "met" for r in rows))
        grouped = self.plan("早餐和午餐想吃牛肉，晚餐想吃鸡胸肉")
        self.assert_food(grouped, "breakfast", "牛肉")
        self.assert_food(grouped, "lunch", "牛肉")
        self.assert_food(grouped, "dinner", "鸡胸肉")
        daily = self.plan("明天想吃鸡胸肉")
        rows = [r for r in daily["review"] if "鸡胸肉" in r["rule"]]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["scope"], "全天")
        self.assertIn("至少一餐", rows[0]["rule"])
        self.assertIn("命中：", rows[0]["actual"])
        for part in daily["explanation_detail"]["meals"]:
            self.assertTrue(any("鸡胸肉" in line for line in part["lines"]))
        self.assertEqual(expand_meal_scopes("三餐总热量不超过2400大卡"), "三餐总热量不超过2400大卡")

    def test_unmet_preferences_not_reclassified_and_hard_constraints_win(self):
        plan = self.plan("三餐都想吃牛肉", vegetarian=True)
        rows = [r for r in plan["review"] if "优先安排 牛肉" == r["rule"]]
        self.assertEqual(len(rows), 3)
        self.assertEqual([r["status"] for r in rows], ["unmet"] * 3)
        self.assertEqual(sum("未满足" in s for s in plan["explanation_detail"]["review"]), 3)
        self.assertFalse(any("牛肉" == i["name"] for m in plan["meals"] for i in m["ingredients"]))
        mixed = self.plan("三餐都想吃牛肉，早餐不吃牛肉")
        by_scope = {r["scope"]: r["status"] for r in mixed["review"] if r["rule"] == "优先安排 牛肉"}
        self.assertEqual(by_scope, {"早餐": "unmet", "午餐": "met", "晚餐": "met"})
        outcome = self.client.post("/api/plans", headers=self.member,
                                   json={"message": "每餐必须吃牛肉", "vegetarian": True})
        self.assertEqual(outcome.status_code, 422)

    def test_soft_preference_scope_verified(self):
        plan = self.plan("早餐想吃鸡肉，午餐想吃点辣的，晚上想少吃一点")
        self.assertTrue(any(r["scope"] == "早餐" and "鸡肉" in r["rule"] and r["status"] == "met" for r in plan["review"]))
        self.assertTrue(any(r["scope"] == "午餐" and "微辣" in r["rule"] and r["status"] == "met" for r in plan["review"]))
        self.assertTrue(any(r["scope"] == "晚餐" and "少吃一点" in r["rule"] and r["status"] == "met" for r in plan["review"]))

    def test_admin_permission_and_user_management(self):
        dish_admin = self.login("admin", "food-demo")
        self.assertEqual(self.client.get("/api/me", headers=dish_admin).json()["role"], "dish_admin")
        self.assertEqual(self.client.get("/api/me", headers=self.admin).json()["role"], "user_admin")
        self.assertEqual(self.client.get("/api/users", headers=dish_admin).status_code, 403)
        self.assertEqual(self.client.post("/api/users", headers=dish_admin, json={}).status_code, 403)
        self.assertEqual(self.client.get("/api/records", headers=dish_admin).status_code, 403)
        self.assertEqual(self.client.get("/api/dishes", headers=self.admin).status_code, 403)
        self.assertEqual(self.client.get("/api/ingredients", headers=self.admin).status_code, 403)
        self.assertEqual(self.client.post("/api/dishes", headers=self.admin, json={}).status_code, 403)
        self.assertEqual(self.client.put("/api/dishes/1/image", headers=self.admin, content=b"").status_code, 403)
        for path in ("/profile", "/targets", "/plans", "/records", "/stats"):
            self.assertEqual(self.client.get("/api" + path, headers=self.admin).status_code, 403)
        self.assertEqual(self.client.post("/api/plans", headers=self.admin, json={}).status_code, 403)
        self.assertEqual(self.client.get("/api/users", headers=self.member).status_code, 403)
        for role in ("user_admin", "dish_admin"):
            data = {"username": "new-member", "password": "new-pass-123", "display_name": "同学", "role": role}
            self.assertEqual(self.client.post("/api/auth/register", json=data).status_code, 422)
            self.assertEqual(self.client.post("/api/users", headers=self.admin, json=data).status_code, 422)
        new = self.client.post("/api/users", headers=self.admin, json={"username": "new-member", "display_name": "同学", "password": "new-pass-123"})
        self.assertEqual(new.status_code, 201, new.text)
        uid = new.json()["id"]
        old = self.login("new-member", "new-pass-123")
        listing = self.client.get("/api/users", headers=self.admin).json()["items"]
        self.assertTrue(all("password_hash" not in u for u in listing))
        self.assertEqual(self.client.put(f"/api/users/{uid}/enabled", headers=self.admin, json={"enabled": False}).status_code, 204)
        self.assertEqual(self.client.get("/api/me", headers=old).status_code, 401)
        self.assertEqual(self.client.post("/api/auth/login", json={"username":"new-member","password":"new-pass-123"}).status_code, 401)
        self.assertEqual(self.client.put(f"/api/users/{uid}/enabled", headers=self.admin, json={"enabled": True}).status_code, 204)
        active = self.login("new-member", "new-pass-123")
        self.assertEqual(self.client.put(f"/api/users/{uid}/password", headers=self.admin, json={"password":"changed-pass-123"}).status_code, 204)
        self.assertEqual(self.client.get("/api/me", headers=active).status_code, 401)
        self.login("new-member", "changed-pass-123")
        own_id = self.client.get("/api/me", headers=self.admin).json()["id"]
        self.assertEqual(self.client.put(f"/api/users/{own_id}/enabled", headers=self.admin, json={"enabled":False}).status_code, 422)
        self.assertEqual(self.client.put(f"/api/users/{own_id}/password", headers=self.admin,
                                         json={"password": "my-new-password"}).status_code, 204)
        self.assertEqual(self.client.get("/api/me", headers=self.admin).status_code, 401)
        self.login("user_admin", "my-new-password")

    def test_role_changes_require_fresh_login_and_preserve_member_data(self):
        profile = self.client.get("/api/profile", headers=self.member).json()
        uid = self.client.get("/api/me", headers=self.member).json()["id"]
        url = f"/api/users/{uid}/role"
        for auth in (self.member, self.login("admin", "food-demo")):
            self.assertEqual(self.client.put(url, headers=auth, json={"role": "user_admin"}).status_code, 403)
        own_id = self.client.get("/api/me", headers=self.admin).json()["id"]
        self.assertEqual(self.client.put(f"/api/users/{own_id}/role", headers=self.admin,
                                         json={"role": "member"}).status_code, 422)
        for role in ("member", "admin", "other"):
            self.assertEqual(self.client.put(url, headers=self.admin, json={"role": role}).status_code, 422)
        auth = self.member
        for role in ("dish_admin", "user_admin", "dish_admin", "member", "user_admin", "member"):
            with self.subTest(role=role):
                self.assertEqual(self.client.put(url, headers=self.admin, json={"role": role}).status_code, 204)
                self.assertEqual(self.client.get("/api/me", headers=auth).status_code, 401)
                auth = self.login("demo", "food-demo")
                self.assertEqual(self.client.get("/api/me", headers=auth).json()["role"], role)
                self.assertEqual(self.client.get("/api/users", headers=auth).status_code, 200 if role == "user_admin" else 403)
                self.assertEqual(self.client.get("/api/profile", headers=auth).status_code, 200 if role == "member" else 403)
        self.assertEqual(self.client.get("/api/profile", headers=auth).json(), profile)

    def test_user_admin_can_reset_disable_and_enable_other_admins(self):
        other = self.login("admin", "food-demo")
        uid = self.client.get("/api/me", headers=other).json()["id"]
        base = f"/api/users/{uid}"
        for action, data in (("password", {"password": "changed-pass"}), ("enabled", {"enabled": False})):
            self.assertEqual(self.client.put(f"{base}/{action}", headers=other, json=data).status_code, 403)
        for role, password in (("dish_admin", "first-pass"), ("user_admin", "second-pass")):
            with self.subTest(role=role):
                if role == "user_admin":
                    self.assertEqual(self.client.put(base + "/role", headers=self.admin, json={"role": role}).status_code, 204)
                    other = self.login("admin", "first-pass")
                self.assertEqual(self.client.put(base + "/password", headers=self.admin,
                                                 json={"password": password}).status_code, 204)
                self.assertEqual(self.client.get("/api/me", headers=other).status_code, 401)
                other = self.login("admin", password)
                self.assertEqual(self.client.put(base + "/enabled", headers=self.admin, json={"enabled": False}).status_code, 204)
                self.assertEqual(self.client.get("/api/me", headers=other).status_code, 401)
                self.assertEqual(self.client.post("/api/auth/login", json={"username": "admin", "password": password}).status_code, 401)
                self.assertEqual(self.client.put(base + "/enabled", headers=self.admin, json={"enabled": True}).status_code, 204)
                other = self.login("admin", password)
                self.assertEqual(self.client.get("/api/me", headers=other).json()["role"], role)

    def test_delete_plan_is_owner_only_and_keeps_intake(self):
        plan = self.plan("三餐都想吃牛肉")
        m = plan["meals"][0]
        saved = self.client.post("/api/records", headers=self.member, json={"dish_id":m["dish_id"], "meal":m["meal"],
                    "eaten_on":date.today().isoformat(), "portions":m["portions"], "plan_id":plan["id"], "plan_meal":m["meal"]})
        self.assertEqual(saved.status_code, 201, saved.text)
        other = self.client.post("/api/users", headers=self.admin, json={"username":"other","display_name":"其他","password":"other-123"})
        self.assertEqual(other.status_code, 201)
        other_auth = self.login("other", "other-123")
        url = "/api/plans/" + plan["id"]
        self.assertEqual(self.client.delete(url, headers=other_auth).status_code, 404)
        self.assertEqual(self.client.delete(url, headers=self.admin).status_code, 403)
        self.assertEqual(self.client.get(url+"/trace", headers=self.member).status_code, 200)
        self.assertEqual(self.client.delete(url, headers=self.member).status_code, 204)
        self.assertEqual(self.client.get(url, headers=self.member).status_code, 404)
        self.assertEqual(self.client.get(url+"/trace", headers=self.member).status_code, 404)
        self.assertEqual(self.client.get("/api/plans", headers=self.member).json()["total"], 0)
        self.assertEqual(self.client.get("/api/records", headers=self.member).json()["total"], 1)
        self.assertFalse((self.folder/"agent_runs"/str(plan["user_id"])/(plan["id"]+".json")).exists())
        self.assertEqual(self.store.pending_count(), 0)

    def test_edit_seed_preserve_records_and_restart(self):
        plan = self.plan("早餐想吃鸡肉")
        old = plan["meals"][0]
        payload = {"dish_id":old["dish_id"], "meal":old["meal"], "eaten_on":date.today().isoformat(),
                   "portions":old["portions"], "plan_id":plan["id"], "plan_meal":old["meal"]}
        self.assertEqual(self.client.post("/api/records", headers=self.member, json=payload).status_code, 201)
        existing = self.client.get("/api/records", headers=self.member).json()["items"][0]
        edit = {"name":"管理员修改测试","meal":"lunch","flavor":"家常","description":"更新配方",
                "ingredients":[{"id":self.foods["燕麦"],"grams":80},{"id":self.foods["牛肉"],"grams":90}]}
        url = "/api/dishes/" + str(old["dish_id"])
        self.assertEqual(self.client.put(url, headers=self.member, json=edit).status_code, 403)
        self.assertEqual(self.client.put(url, headers=self.admin, json=edit).status_code, 403)
        self.assertEqual(self.client.put(url, headers=self.login("admin", "food-demo"), json=edit).status_code, 200)
        self.assertEqual(self.client.get("/api/plans/"+plan["id"], headers=self.member).json(), plan)
        self.assertEqual(self.client.get("/api/records", headers=self.member).json()["items"][0], existing)
        self.assertEqual(self.client.post("/api/records", headers=self.member, json=payload).status_code, 201)
        record = self.client.get("/api/records", headers=self.member).json()["items"][0]
        self.assertEqual(record["dish_name"], old["name"])
        self.assertEqual(record["grams"], old["grams"])
        self.assertEqual(record["kcal"], old["nutrients"]["kcal"])
        self.store.initialize()
        dishes, count = self.store.dishes()
        self.assertEqual(count, 300)
        changed = next(d for d in dishes if d["id"] == old["dish_id"])
        self.assertEqual(changed["name"], edit["name"])
        self.assertEqual(changed["grams"], 170)
        self.assertNotIn(old["name"], {d["name"] for d in dishes})


class ModelRound5(unittest.TestCase):
    def test_model_cannot_change_meal_scope_or_review(self):
        with TemporaryDirectory() as folder:
            settings = Settings(sql_backend="sqlite", deepseek_api_key="mock-key")
            with TestClient(create_app(Path(folder), settings=settings)) as client:
                login = client.post("/api/auth/login", json={"username":"demo","password":"food-demo"}).json()
                headers = {"Authorization":"Bearer "+login["token"]}
                for malicious in (False, True):
                    def provider(_url, **kwargs):
                        payload = json.loads(kwargs["json"]["messages"][1]["content"])
                        if "clauses" in payload:
                            # Incorrect model collapses every scope to a daily wish.
                            return response({"clauses": [{"id": c["id"], "status":"applied", "intent":{"prefer":["牛肉"]}} for c in payload["clauses"]]})
                        self.assertEqual(len(payload["meals"]), 3)
                        self.assertTrue(any("未满足" in line for line in payload["verified_review"].values()))
                        if malicious:
                            return response({"meals":{}, "review_order":[], "text":"全部满足"})
                        return response({"meals":{m:list(reversed(keys)) for m, keys in payload["scope_facts"].items()},
                                         "review_order":list(reversed(payload["verified_review"]))})
                    with patch("backend.intent_client.DeepSeekIntentClient._post", side_effect=provider) as post:
                        r = client.post("/api/plans", headers=headers, json={"message":"三餐都想吃牛肉","vegetarian":True})
                        self.assertEqual(r.status_code, 201, r.text)
                        self.assertEqual(post.call_count, 2)
                    plan = r.json()
                    self.assertEqual(plan["explanation_diagnostics"]["state"], "invalid_output" if malicious else "ok")
                    rows = [row for row in plan["review"] if row["rule"]=="优先安排 牛肉"]
                    self.assertEqual(len(rows), 3)
                    self.assertEqual([row["status"] for row in rows], ["unmet"]*3)
                    self.assertEqual(sum("未满足" in line for line in plan["explanation_detail"]["review"]), 3)
