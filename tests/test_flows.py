from datetime import date
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
from shutil import rmtree
from tempfile import TemporaryDirectory
import unittest
import os
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from PIL import Image

from backend.api import create_app
from backend.config import Settings
from backend.mysql import MySQLStore
from backend.plan_service import PlanService
from backend.seed import DISHES, INGREDIENTS
from backend.seed_expansion import DISHES as ADDITIONAL_DISHES
from backend.seed_catalog import DISHES as CATALOG_DISHES
from backend.storage import Store, password_hash


def model_reply(*clauses):
    request = httpx.Request("POST", "https://api.deepseek.com/chat/completions")
    return httpx.Response(200, request=request, json={
        "choices": [{"message": {"content": json.dumps({"clauses": clauses})}}],
    })


def applied(number, **intent):
    return {"id": number, "status": "applied", "intent": intent}


def setUpModule():
    global explanation_patch
    explanation_patch = patch("backend.intent_client.DeepSeekIntentClient.explain_plan",
                              return_value=(None, {"state": "invalid_output", "attempts": 1}))
    explanation_patch.start()


def tearDownModule():
    explanation_patch.stop()


class FoodFlows(unittest.TestCase):
    def setUp(self):
        root = (Path(__file__).resolve().parents[1] / "runtime").resolve()
        root.mkdir(exist_ok=True)
        directory = root / f"test-{uuid4().hex}"
        directory.mkdir()
        self.addCleanup(self.cleanup_scratch, root, directory)
        database = os.environ.get("FOOD_TEST_MYSQL_DATABASE")
        settings = Settings(sql_backend="sqlite", mongo_uri=None)
        if database:
            if not database.startswith("food_sequence_test_"):
                raise ValueError("请使用 food_sequence_test_ 前缀的专用空测试库。")
            settings = replace(Settings.load(), mysql_database=database, mongo_database=database)
            self.empty_test_database(settings)
        self.client = self.enterContext(TestClient(create_app(directory, settings=settings)))
        self.member = self.sign_in("demo")

    @staticmethod
    def empty_test_database(settings):
        store = MySQLStore(settings)
        try:
            store.initialize(seed=False)
            with store.connection() as db:
                for table in ("document_deletions", "seed_recipes", "intake_record_weights", "disabled_users", "document_outbox", "plan_meals", "plans", "manual_intake_records", "intake_records", "intake_daily_meals",
                              "sessions", "profile_exclusions", "dish_ingredients", "dishes", "profiles", "ingredients", "users"):
                    db.execute(f"DELETE FROM {table}")
        finally:
            store.close()

    @staticmethod
    def cleanup_scratch(root, directory):
        target = directory.resolve()
        if target.parent == root and target.name.startswith("test-"):
            rmtree(target)

    def sign_in(self, username):
        res = self.client.post("/api/auth/login", json={"username": username, "password": "food-demo"})
        self.assertEqual(res.status_code, 200)
        return {"Authorization": "Bearer " + res.json()["token"]}

    def test_plan_combines_hard_exclusions_and_persists_result(self):
        items = self.client.get("/api/ingredients", headers=self.member).json()
        by_name = {i["name"]: i["id"] for i in items}
        profile = self.client.get("/api/profile", headers=self.member).json()
        profile["excluded_ingredients"] = [by_name["花生"]]
        res = self.client.put("/api/profile", json=profile, headers=self.member)
        self.assertEqual(res.status_code, 200, res.text)
        res = self.client.post("/api/plans", headers=self.member, json={
            "message": "帮我安排三餐，蛋奶素，不吃辣，对核桃过敏",
            "exclude": [by_name["鸡蛋"]],
        })
        self.assertEqual(res.status_code, 201, res.text)
        plan = res.json()
        self.assertEqual([d["meal"] for d in plan["meals"]], ["breakfast", "lunch", "dinner"])
        forbidden = {by_name[name] for name in ("花生", "核桃", "鸡蛋", "辣椒")}
        forbidden.update(i["id"] for i in items if i["category"] in {"meat", "seafood"})
        selected = {i["id"] for meal in plan["meals"] for i in meal["ingredients"]}
        self.assertFalse(forbidden & selected)
        self.assertAlmostEqual(plan["totals"]["kcal"], sum(d["nutrients"]["kcal"] for d in plan["meals"]), delta=.2)
        self.assertEqual(self.client.get("/api/plans/" + plan["id"], headers=self.member).json(), plan)
        self.assertEqual(self.client.get("/api/plans/" + plan["id"], headers=self.sign_in("admin")).status_code, 403)
        trace = self.client.get("/api/plans/" + plan["id"] + "/trace", headers=self.member)
        self.assertEqual(trace.status_code, 200)
        self.assertEqual(trace.json()["intent"], plan["intent"])
        self.assertEqual(trace.json()["tool_calls"], plan["tools"])
        self.assertEqual(self.client.get("/api/plans/" + plan["id"] + "/trace",
                                         headers=self.sign_in("admin")).status_code, 403)

    def test_natural_request_combines_meal_food_and_daily_targets(self):
        response = self.client.post("/api/plans", headers=self.member, json={"message": (
            "我最近在健身，想要蛋白质多一点，早餐一定要有鸡蛋，午餐想吃鸡胸肉，"
            "对花生和虾过敏，晚饭少吃主食，全天总热量在1600到1800大卡，蛋白质至少90克"
        )})
        self.assertEqual(response.status_code, 201, response.text)
        plan = response.json()
        self.assertEqual(plan["intent"]["interpreter"], "local")
        self.assertTrue(plan["intent"]["high_protein"])
        self.assertTrue(plan["intent"]["meals"]["dinner"]["low_carb"])
        self.assertIn("鸡蛋", {item["name"] for item in plan["meals"][0]["ingredients"]})
        self.assertTrue(1600 <= plan["totals"]["kcal"] <= 1800)
        self.assertGreaterEqual(plan["totals"]["protein"], 90)
        selected = {item["name"] for meal in plan["meals"] for item in meal["ingredients"]}
        self.assertFalse(selected & {"花生", "虾仁"})

    def test_everyday_digestibility_request_produces_soft_meals(self):
        for text in ("我最近肚子不舒服，想吃点容易消化的", "想吃点软烂好消化的，少放点油，不吃鸡蛋和奶制品"):
            with self.subTest(text=text):
                response = self.client.post("/api/plans", headers=self.member, json={"message": text})
                self.assertEqual(response.status_code, 201, response.text)
                plan = response.json()
                self.assertEqual(plan["intent"]["interpreter"], "local")
                self.assertTrue(plan["intent"]["soft_texture"])
                self.assertTrue(plan["intent"]["light_oil"])
                self.assertEqual(plan["intent"]["flavor"], "清淡")
                self.assertEqual(len(plan["meals"]), 3)
                self.assertTrue(all(meal["soft_texture"] for meal in plan["meals"]))
                if "不吃鸡蛋" in text:
                    used = {item["name"] for meal in plan["meals"] for item in meal["ingredients"]}
                    self.assertFalse(used & {"鸡蛋", "低脂牛奶", "无糖酸奶"})

    def test_expanded_catalog_can_exclude_every_original_ingredient(self):
        items = self.client.get("/api/ingredients", headers=self.member).json()
        original_names = {entry[0] for entry in INGREDIENTS}
        # Block all original ingredients and one ingredient from each of seven
        # independent vegan recipe families.
        extra_names = {next(iter(recipe)) for _, _, _, _, recipe in ADDITIONAL_DISHES[:21:3]}
        excluded = {item["id"] for item in items if item["name"] in original_names | extra_names}
        self.assertEqual(len(excluded), len(INGREDIENTS) + 7)
        response = self.client.post("/api/plans", headers=self.member, json={
            "message": "我想吃全素，一点都不能辣", "exclude": sorted(excluded),
        })
        self.assertEqual(response.status_code, 201, response.text)
        plan = response.json()
        self.assertEqual([meal["meal"] for meal in plan["meals"]], ["breakfast", "lunch", "dinner"])
        self.assertFalse(excluded & {item["id"] for meal in plan["meals"] for item in meal["ingredients"]})

    def test_reports_explicit_lunch_flavor_and_reallocates_energy_for_a_lighter_dinner(self):
        ingredients = self.client.get("/api/ingredients", headers=self.member).json()
        excluded = {i["id"] for i in ingredients if i["name"] in {"番茄", "土豆", "小白菜", "茄子"}}
        profile = self.client.get("/api/profile", headers=self.member).json()
        profile.update(sex="male", age=25, height_cm=176, weight_kg=69.8, activity="high",
                       goal="maintain", preferred_flavor="清淡", excluded_ingredients=sorted(excluded))
        response = self.client.put("/api/profile", headers=self.member, json=profile)
        self.assertEqual(response.status_code, 200, response.text)

        start = "明天早上我想吃面，中午吃点辣的"
        base = self.client.post("/api/plans", headers=self.member, json={"message": start, "vegetarian": True}).json()
        response = self.client.post("/api/plans", headers=self.member, json={
            "message": start + "，晚上想少吃点", "vegetarian": True,
        })
        self.assertEqual(response.status_code, 201, response.text)
        plan = response.json()
        breakfast, lunch, dinner = plan["meals"]
        self.assertIn("荞麦", breakfast["name"])
        self.assertEqual(lunch["flavor"], "微辣")
        self.assertLess(dinner["nutrients"]["kcal"], base["meals"][2]["nutrients"]["kcal"])
        self.assertEqual(plan["targets"]["energy_center"], base["targets"]["energy_center"])
        self.assertFalse(excluded & {i["id"] for meal in plan["meals"] for i in meal["ingredients"]})
        self.assertTrue(any("午餐安排了微辣" in line for line in plan["explanation"]))
        self.assertTrue(any("晚餐「少吃一点」" in line for line in plan["explanation"]))
        self.assertFalse(any("三餐中有" in line for line in plan["explanation"]))

        constrained = self.client.post("/api/plans", headers=self.member, json={
            "message": start + "，晚上想少吃点，晚餐至少1000大卡", "vegetarian": True,
        }).json()
        self.assertGreaterEqual(constrained["meals"][2]["nutrients"]["kcal"], 1000)
        self.assertEqual(constrained["size_preferences"]["dinner"]["candidate_dishes"], 0)

    def test_impossible_numeric_target_or_required_food_does_not_relax_constraints(self):
        for message in (
            "午餐必须吃牛肉，但全天不吃牛肉",
            "热量不超过200大卡",
            "热量至少2000大卡，热量不超过1600大卡",
        ):
            with self.subTest(message=message):
                response = self.client.post("/api/plans", headers=self.member, json={"message": message})
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.client.get("/api/plans", headers=self.member).json()["total"], 0)

    def test_relational_plan_survives_document_failure_and_retry(self):
        service = self.client.app.state.plan_service
        # Prevent the periodic worker from flushing before the failure assertion.
        with service.lock:
            response = self.client.post("/api/plans", headers=self.member, json={})
            self.assertEqual(response.status_code, 201, response.text)
            plan = response.json()
            self.assertEqual(service.store.pending_count(), 1)
            with patch.object(service.documents, "get", return_value=None):
                self.assertEqual(self.client.get("/api/plans/" + plan["id"] + "/trace",
                                                 headers=self.member).status_code, 202)
        with patch.object(service.documents, "save", side_effect=OSError("temporary offline")):
            service.flush()
        self.assertEqual(self.client.get("/api/plans/" + plan["id"], headers=self.member).json(), plan)
        # A newly created service also resumes delivery, as it would after restart.
        restarted = PlanService(service.store, service.documents)
        restarted.flush()
        self.assertEqual(service.store.pending_count(), 0)
        with service.store.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) AS total FROM plan_meals WHERE plan_id=?",
                                       (plan["id"],)).fetchone()["total"], 3)
            db.execute("UPDATE document_outbox SET delivered=0 WHERE plan_id=?", (plan["id"],))
        restarted.flush()
        trace = self.client.get("/api/plans/" + plan["id"] + "/trace", headers=self.member)
        self.assertEqual(trace.json()["plan_id"], plan["id"])

    def test_unknown_or_impossible_restrictions_do_not_create_a_plan(self):
        unknown = self.client.post("/api/plans", headers=self.member, json={"message": "不吃芝麻"})
        self.assertEqual(unknown.status_code, 422)
        self.assertIn("芝麻", unknown.json()["detail"])
        items = self.client.get("/api/ingredients", headers=self.member).json()
        impossible = self.client.post("/api/plans", headers=self.member, json={"exclude": [i["id"] for i in items]})
        self.assertEqual(impossible.status_code, 422)
        self.assertIn("早餐", impossible.json()["detail"])
        self.assertEqual(self.client.get("/api/plans", headers=self.member).json()["total"], 0)

    def test_records_drive_statistics_and_are_user_scoped(self):
        admin = self.sign_in("admin")
        today = date.today().isoformat()
        catalog = self.client.get("/api/dishes", headers=self.member, params={"q": "香蕉燕麦酸奶碗"}).json()
        meal = {"dish_id": catalog["items"][0]["id"], "eaten_on": today, "meal": "breakfast", "portions": 1.25}
        res = self.client.post("/api/records", json=meal, headers=self.member)
        self.assertEqual(res.status_code, 201, res.text)
        record_url = "/api/records/" + str(res.json()["id"])
        self.assertEqual(self.client.delete(record_url, headers=admin).status_code, 403)
        data = self.client.get("/api/stats", headers=self.member).json()
        self.assertEqual(data["records"], 1)
        self.assertEqual(data["days"][-1]["meals"]["breakfast"]["entries"], 1)
        record = self.client.get("/api/records", headers=self.member).json()["items"][0]
        self.assertAlmostEqual(data["totals"]["kcal"], record["kcal"], delta=.1)
        fresh_plan = self.client.post("/api/plans", headers=self.member, json={}).json()
        self.assertTrue(any("近 7 天饮食记录共 1 条" in line for line in fresh_plan["explanation"]))
        self.assertEqual(self.client.delete(record_url, headers=self.member).status_code, 204)
        self.assertEqual(self.client.get("/api/stats", headers=self.member).json()["records"], 0)

    def test_catalog_pagination_role_and_image_processing(self):
        first, second = [self.client.get("/api/dishes", headers=self.member, params={"page": n, "size": 2}).json()
                         for n in (1, 2)]
        self.assertGreater(first["total"], 2)
        self.assertFalse({d["id"] for d in first["items"]} & {d["id"] for d in second["items"]})
        items = self.client.get("/api/ingredients", headers=self.member).json()
        by_name = {item["name"]: item["id"] for item in items}
        dish = {"name": "燕麦测试盘", "meal": "breakfast", "flavor": "清淡", "description": "",
                "ingredients": [{"id": by_name["燕麦"], "grams": 75}, {"id": by_name["苹果"], "grams": 90}]}
        self.assertEqual(self.client.post("/api/dishes", json=dish, headers=self.member).status_code, 403)
        admin = self.sign_in("admin")
        created = self.client.post("/api/dishes", json=dish, headers=admin)
        self.assertEqual(created.status_code, 201, created.text)
        url = f"/api/dishes/{created.json()['id']}/image"
        sample = BytesIO()
        Image.new("RGBA", (1400, 900), (220, 170, 100, 180)).save(sample, "PNG")
        self.assertEqual(self.client.put(url, content=sample.getvalue(), headers=self.member).status_code, 403)
        self.assertEqual(self.client.put(url, content=b"not an image", headers=admin).status_code, 422)
        res = self.client.put(url, content=sample.getvalue(), headers=admin)
        self.assertEqual(res.status_code, 200, res.text)
        photo = self.client.get(res.json()["image_url"])
        with Image.open(BytesIO(photo.content)) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (720, 463))


class AdminUpgrade(unittest.TestCase):
    def test_split_legacy_admin_preserves_members_and_does_not_promote_namesakes(self):
        with TemporaryDirectory() as folder:
            store = Store(Path(folder) / "food.sqlite3")
            with store.connection() as db:
                db.execute("""CREATE TABLE users (
                    id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('member', 'admin')))""")
                schema = Path(__file__).resolve().parents[1] / "backend" / "schema.sql"
                db.executescript(schema.read_text(encoding="utf-8"))
                db.executemany("INSERT INTO users VALUES (?, ?, ?, ?)", [
                    (1, "user_admin", password_hash("member-pass"), "member"),
                    (2, "admin", password_hash("previous-pass"), "admin"),
                    (3, "inactive", password_hash("inactive-pass"), "member"),
                ])
                db.execute("INSERT INTO profiles VALUES (1, '已有用户', 26, 'female', 165, 61, 'light', 'maintain', '清淡')")
                db.execute("INSERT INTO disabled_users VALUES (3)")
                db.execute("""INSERT INTO manual_intake_records(user_id,record_kind,dish_name,eaten_on,meal)
                              VALUES (1,'custom','原记录','2026-12-10','lunch')""")
            old_admin = store.login("admin", "previous-pass")
            member = store.login("user_admin", "member-pass")
            store.initialize()
            store.initialize()
            self.assertIsNone(store.user(old_admin))
            self.assertEqual(store.user(member)["role"], "member")
            self.assertEqual(store.profile(1)["display_name"], "已有用户")
            self.assertEqual(store.records(1, 1, 10)[0][0]["dish_name"], "原记录")
            self.assertIsNone(store.login("inactive", "inactive-pass"))
            self.assertEqual(store.user(store.login("admin", "previous-pass"))["role"], "dish_admin")
            self.assertEqual(store.user(store.login("user_admin_2", "previous-pass"))["role"], "user_admin")
            self.assertEqual(store.users()[1], 4)


class CatalogUpgrade(unittest.TestCase):
    def test_old_database_gets_new_dishes_while_preserving_existing_rows(self):
        with TemporaryDirectory() as folder:
            store = Store(Path(folder) / "food.sqlite3")
            with patch("backend.storage.ADDITIONAL_DISHES", []), patch("backend.storage.ADDITIONAL_INGREDIENTS", []), patch("backend.storage.CATALOG_DISHES", []):
                store.initialize()
            custom_id = store.create_dish({
                "name": "自定义红薯拼盘", "meal": "lunch", "flavor": "清淡", "description": "",
                "ingredients": [{"id": 7, "grams": 150}],
            })
            store.set_image(custom_id, "dish-existing.jpg")
            profile = store.profile(1)
            profile.update(display_name="已有用户", excluded_ingredients=[25])
            store.save_profile(1, profile)
            old_record = store.log_meal(1, {
                "dish_id": custom_id, "meal": "lunch", "eaten_on": date.today(), "portions": 1,
            })

            store.initialize()
            store.initialize()
            dishes, count = store.dishes()
            self.assertEqual(count, len(DISHES) + len(ADDITIONAL_DISHES) + len(CATALOG_DISHES) + 1)
            self.assertEqual(len({item["name"] for item in dishes}), count)
            self.assertEqual(store.profile(1), profile)
            self.assertEqual(store.records(1, 1, 8)[0][0]["id"], old_record)
            self.assertEqual(store.dishes(query="自定义红薯拼盘")[0][0]["image_url"], "/images/dish-existing.jpg")


class ModelInterpretation(unittest.TestCase):
    def test_plan_accepts_recipe_tags_alternatives_and_per_meal_ranges(self):
        with TemporaryDirectory() as folder, TestClient(
            create_app(Path(folder), settings=Settings(sql_backend="sqlite"))
        ) as client:
            token = client.post("/api/auth/login", json={"username": "demo", "password": "food-demo"}).json()["token"]
            headers = {"Authorization": "Bearer " + token}
            response = client.post("/api/plans", headers=headers, json={"message": (
                "早餐必须喝粥，午餐鸡胸肉或牛肉任选一种，晚餐不超过500大卡，"
                "全天至少80克蛋白质，不吃花生"
            )})
            self.assertEqual(response.status_code, 201, response.text)
            plan = response.json()
            breakfast, lunch, dinner = plan["meals"]
            self.assertIn("粥", breakfast["name"] + breakfast["description"])
            lunch_ingredients = {item["name"] for item in lunch["ingredients"]}
            self.assertTrue(lunch_ingredients & {"鸡胸肉", "牛肉"})
            self.assertLessEqual(dinner["nutrients"]["kcal"], 500)
            self.assertGreaterEqual(plan["totals"]["protein"], 80)
            self.assertNotIn("花生", {item["name"] for meal in plan["meals"] for item in meal["ingredients"]})
            impossible = client.post("/api/plans", headers=headers, json={"message": "晚餐热量不超过1大卡"})
            self.assertEqual(impossible.status_code, 422, impossible.text)
            self.assertIn("晚餐", impossible.json()["detail"])

    def test_model_produces_new_constraints_and_reports_unavailable_data(self):
        settings = Settings(sql_backend="sqlite", deepseek_api_key="test-key")
        with TemporaryDirectory() as folder, TestClient(create_app(Path(folder), settings=settings)) as client:
            token = client.post("/api/auth/login", json={"username": "demo", "password": "food-demo"}).json()["token"]
            headers = {"Authorization": "Bearer " + token}
            response = model_reply(
                applied(1, meals={"lunch": {"require_dishes": ["冬瓜鸡丝软烩饭"]}}),
                applied(2, meals={"dinner": {"nutrients": {"kcal": {"max": 520}}, "portion_size": "smaller"}}),
                {"id": 3, "status": "unresolved", "reason": "missing_data", "required": False},
            )
            with patch("backend.intent_client.DeepSeekIntentClient._post", return_value=response):
                result = client.post("/api/plans", headers=headers, json={"message": (
                    "中午就定那个鸡丝冬瓜烩饭，晚上给我压到五百二十千卡内，能少花些最好"
                )})
            self.assertEqual(result.status_code, 201, result.text)
            plan = result.json()
            self.assertEqual(plan["intent"]["interpreter"], "deepseek")
            self.assertEqual(plan["meals"][1]["name"], "冬瓜鸡丝软烩饭")
            self.assertLessEqual(plan["meals"][2]["nutrients"]["kcal"], 520)
            self.assertTrue(any("能少花些最好" in note for note in plan["intent"]["notes"]))

            response = model_reply({"id": 1, "status": "unresolved", "reason": "missing_data", "required": True})
            with patch("backend.intent_client.DeepSeekIntentClient._post", return_value=response):
                denied = client.post("/api/plans", headers=headers, json={"message": "整天必须控制在25元内"})
            self.assertEqual(denied.status_code, 422, denied.text)
            self.assertIn("25元内", denied.json()["detail"])

    def test_everyday_energy_request_uses_normal_targets_even_if_model_asks_to_clarify(self):
        message = "我最近没精神，想吃点能让我补充能量活力满满的"
        context = {"id": 1, "status": "context"}
        for key, model_result, expected_source in (
            ("", model_reply(), "local"),
            ("test-key", model_reply(context, applied(2, balanced_energy=True)), "deepseek"),
            ("test-key", model_reply(context, {"id": 2, "status": "unresolved", "reason": "ambiguous"}), "local_fallback"),
        ):
            with self.subTest(expected_source=expected_source), TemporaryDirectory() as folder:
                settings = Settings(sql_backend="sqlite", deepseek_api_key=key)
                with TestClient(create_app(Path(folder), settings=settings)) as client:
                    self.assertEqual(client.get("/api/health").json()["deepseek_configured"], bool(key))
                    login = client.post("/api/auth/login", json={"username": "demo", "password": "food-demo"}).json()
                    headers = {"Authorization": "Bearer " + login["token"]}
                    baseline = client.get("/api/targets", headers=headers).json()["energy_center"]
                    with patch("backend.intent_client.DeepSeekIntentClient._post", return_value=model_result) as post:
                        response = client.post("/api/plans", headers=headers, json={"message": message})
                    self.assertEqual(post.call_count, int(bool(key)))
                    self.assertEqual(response.status_code, 201, response.text)
                    plan = response.json()
                    self.assertTrue(plan["intent"]["balanced_energy"])
                    self.assertEqual(plan["targets"]["energy_center"], baseline)
                    self.assertEqual(plan["intent"]["interpreter"], expected_source)
                    self.assertEqual(len(plan["meals"]), 3)

    def test_model_output_is_applied_through_the_planner(self):
        settings = Settings(sql_backend="sqlite", deepseek_api_key="test-key")
        with TemporaryDirectory() as folder, TestClient(create_app(Path(folder), settings=settings)) as client:
            login = client.post("/api/auth/login", json={"username": "demo", "password": "food-demo"}).json()
            headers = {"Authorization": "Bearer " + login["token"]}
            items = client.get("/api/ingredients", headers=headers).json()
            chicken = next(i["id"] for i in items if i["name"] == "鸡胸肉")
            message = "午餐安排那种适合训练后补充蛋白质的搭配，晚餐别放花生"
            req = httpx.Request("POST", "https://api.deepseek.com/chat/completions")
            model = model_reply(
                applied(1, meals={"lunch": {"prefer": ["鸡胸肉"], "high_protein": True}}),
                applied(2, meals={"dinner": {"exclude": ["花生"]}}),
            )
            with patch("backend.intent_client.DeepSeekIntentClient._post", return_value=model) as post:
                response = client.post("/api/plans", headers=headers, json={"message": message, "exclude": [chicken]})
            self.assertEqual(response.status_code, 201, response.text)
            self.assertEqual(post.call_args.args[0], str(req.url))
            self.assertEqual(post.call_args.kwargs["headers"], {"Authorization": "Bearer test-key"})
            payload = post.call_args.kwargs["json"]
            self.assertEqual(payload["model"], "deepseek-flash")
            self.assertEqual(payload["thinking"], {"type": "disabled"})
            self.assertEqual(payload["response_format"], {"type": "json_object"})
            outgoing = json.loads(post.call_args.kwargs["json"]["messages"][1]["content"])
            self.assertEqual(set(outgoing), {"request", "vocabulary", "food_aliases", "dishes", "recipe_tags", "recipe_tags_by_meal", "clauses", "catalog_candidates"})
            self.assertIn("冬瓜鸡丝软烩饭", outgoing["dishes"]["lunch"])
            plan = response.json()
            self.assertEqual(plan["intent"]["interpreter"], "deepseek")
            self.assertTrue(plan["intent"]["meals"]["lunch"]["high_protein"])
            self.assertEqual(plan["intent"]["meals"]["dinner"]["excluded_names"], ["花生"])
            self.assertFalse(chicken in {item["id"] for meal in plan["meals"] for item in meal["ingredients"]})

            with patch("backend.intent_client.DeepSeekIntentClient._post", side_effect=httpx.ConnectError("offline")):
                response = client.post("/api/plans", headers=headers, json={"message": message})
                self.assertEqual(response.status_code, 201, response.text)
                self.assertEqual(response.json()["intent"]["semantic_diagnostics"]["state"], "network_error")
                self.assertTrue(response.json()["intent"]["notes"])
                self.assertEqual(response.json()["intent"]["meals"]["dinner"]["excluded_names"], ["花生"])
                local = client.post("/api/plans", headers=headers, json={"message": "不吃花生，清淡一些"})
                self.assertEqual(local.status_code, 201, local.text)
                self.assertEqual(local.json()["intent"]["interpreter"], "local_fallback")

            soft_model = model_reply(
                {"id": 1, "status": "context"}, applied(2, soft_texture=True, light_oil=True, flavor="清淡"),
            )
            with patch("backend.intent_client.DeepSeekIntentClient._post", return_value=soft_model) as post:
                simple = client.post("/api/plans", headers=headers, json={"message": "我最近肚子不舒服，想吃点容易消化的"})
                default = client.post("/api/plans", headers=headers, json={})
            self.assertEqual(post.call_count, 1)
            self.assertEqual(simple.status_code, 201, simple.text)
            self.assertEqual(simple.json()["intent"]["interpreter"], "deepseek")
            self.assertTrue(simple.json()["intent"]["soft_texture"])
            self.assertEqual(default.json()["intent"]["interpreter"], "local")

    def test_model_maps_an_unfamiliar_description_to_a_soft_meal_preference(self):
        settings = Settings(sql_backend="sqlite", deepseek_api_key="test-key")
        req = httpx.Request("POST", "https://api.deepseek.com/chat/completions")
        model = model_reply(applied(1, soft_texture=True, flavor="清淡"))
        with TemporaryDirectory() as folder, TestClient(create_app(Path(folder), settings=settings)) as client:
            login = client.post("/api/auth/login", json={"username": "demo", "password": "food-demo"}).json()
            headers = {"Authorization": "Bearer " + login["token"]}
            with patch("backend.intent_client.DeepSeekIntentClient._post", return_value=model):
                response = client.post("/api/plans", headers=headers, json={"message": "想吃那种勺子一压就散开的饭菜"})
            self.assertEqual(response.status_code, 201, response.text)
            plan = response.json()
            self.assertEqual(plan["intent"]["interpreter"], "deepseek")
            self.assertTrue(all(meal["soft_texture"] for meal in plan["meals"]))

            no_balance = httpx.Response(402, request=req)
            with patch("backend.intent_client.DeepSeekIntentClient._post", return_value=no_balance):
                offline = client.post("/api/plans", headers=headers, json={"message": "我最近肚子不舒服，想吃点容易消化的"})
            self.assertEqual(offline.status_code, 201, offline.text)
            self.assertEqual(offline.json()["intent"]["interpreter"], "local_fallback")


if __name__ == "__main__":
    unittest.main()
