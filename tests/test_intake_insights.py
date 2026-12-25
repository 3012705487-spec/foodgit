"""Integration tests for request-specific energy and actual-record trend reviews."""
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from fastapi.testclient import TestClient
from backend.api import create_app
from backend.config import Settings
from backend.intent_client import DeepSeekIntentClient, ParseOutcome
from backend.request_contract import ClauseAnswer
from backend.nutrition import calculate_targets


class IntakeInsights(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.client = self.enterContext(TestClient(create_app(
            Path(folder), settings=Settings(sql_backend="sqlite", deepseek_api_key="", chroma_enabled=False))))
        login = self.client.post("/api/auth/login", json={"username": "demo", "password": "food-demo"}).json()
        self.client.headers["Authorization"] = "Bearer " + login["token"]
        self.reference = self.client.get("/api/targets").json()
        self.center = self.reference["energy_center"]

    def day(self, offset):
        return (date.today() + timedelta(days=offset)).isoformat()

    def plan(self, message):
        r = self.client.post("/api/plans", json={"message": message})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def actual(self, offset, meal, energy=None, name="测试餐食", kind="custom"):
        payload = {"kind": kind, "eaten_on": self.day(offset), "meal": meal}
        if kind == "custom":
            payload["name"] = name
            if energy is not None:
                payload.update(kcal=energy, protein=energy*.18/4, carbs=energy*.52/4, fat=energy*.30/9)
        r = self.client.post("/api/records/actual", json=payload)
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def full_day(self, offset, energy, name="测试餐食"):
        return [self.actual(offset, meal, energy/3, name) for meal in ("breakfast","lunch","dinner")]

    def stats(self):
        r = self.client.get("/api/stats")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def alert_codes(self):
        return {item["code"] for item in self.stats()["insights"]["alerts"]}

    def test_requests_change_actual_energy_and_preserve_profile(self):
        b = self.plan("清淡")
        l = self.plan("我在减脂，清淡")
        g = self.plan("我正在增肌")
        m = self.plan("我想多吃点")
        lunch = self.plan("午餐想多吃点")
        self.assertEqual(l["intent"]["goal"], "lose")
        self.assertEqual(g["intent"]["goal"], "gain")
        self.assertEqual(m["intent"]["portion_size"], "larger")
        self.assertEqual(lunch["targets"]["energy_center"], self.center)
        self.assertEqual(lunch["intent"]["meals"]["lunch"]["portion_size"], "larger")
        self.assertLess(l["totals"]["kcal"], b["totals"]["kcal"] - 100)
        self.assertGreater(g["totals"]["kcal"], b["totals"]["kcal"] + 100)
        self.assertGreater(m["totals"]["kcal"], b["totals"]["kcal"] + 60)
        for p in (b,l,g,m,lunch):
            self.assertEqual(p["targets"]["profile_energy_center"], self.center)
            band = p["targets"]["ranges"]["kcal"]
            self.assertLessEqual(band["min"], p["totals"]["kcal"])
            self.assertGreaterEqual(band["max"], p["totals"]["kcal"])
        self.assertEqual(self.client.get("/api/targets").json()["energy_center"], self.center)
        self.assertFalse(self.stats()["insights"]["alerts"])  # plans are not intake

    def test_model_cannot_erase_literal_goal(self):
        model = DeepSeekIntentClient("fixture-only")
        self.addCleanup(model.close)
        self.client.app.state.intent_client = model
        wrong = {1: ClauseAnswer.model_validate({"id":1,"status":"applied","intent":{"goal":"maintain"}})}
        with patch.object(model,"parse",return_value=ParseOutcome(answers=wrong)), patch.object(model,"explain_plan",return_value=(None,{"state":"ok"})):
            self.assertEqual(self.plan("我在减脂")["targets"]["goal"], "lose")
        with patch.object(model,"parse",return_value=ParseOutcome()), patch.object(model,"explain_plan",return_value=(None,{"state":"ok"})):
            self.assertEqual(self.plan("我想多吃点")["intent"]["portion_size"], "larger")

    def test_high_streak_and_deleted_record(self):
        high = self.reference["ranges"]["kcal"]["max"] + 200
        self.full_day(-2, high)
        second = self.full_day(-1, high)
        s = self.stats()
        self.assertEqual(s["days"][-1]["assessment"]["status"], "incomplete")
        self.assertEqual(s["days"][-2]["assessment"]["status"], "attention")
        a = next(a for a in s["insights"]["alerts"] if a["code"] == "kcal_high")
        self.assertEqual((a["days"], a["start"], a["end"]), (2,self.day(-2),self.day(-1)))
        r = self.client.delete(f"/api/records/{second[0]['id']}?source=manual")
        self.assertEqual(r.status_code, 204)
        self.assertNotIn("kcal_high", self.alert_codes())

    def test_low_streak_today_and_green_normal(self):
        low = self.reference["ranges"]["kcal"]["min"] - 150
        self.full_day(-2,self.center)
        self.full_day(-1,low)
        self.full_day(0,low)
        s = self.stats()
        self.assertEqual(s["days"][-3]["assessment"]["status"], "balanced")
        self.assertIn("kcal_low", self.alert_codes())
        # Recording a complete day with unknown energy isn't a low-energy judgment.
        day = self.day(-3)
        for meal in ("breakfast","lunch","dinner"):
            self.actual(-3,meal)
        record = next(x for x in self.stats()["days"] if x["date"] == day)
        self.assertEqual(record["assessment"]["status"], "incomplete")
        self.assertFalse(record["assessment"]["issues"])

    def test_no_streak_across_missing_day_and_spicy_distinct_meals(self):
        high = self.reference["ranges"]["kcal"]["max"] + 200
        self.full_day(-3,high)
        self.full_day(-1,self.center,"辣椒炒菜")
        self.assertNotIn("kcal_high",self.alert_codes())
        # Two spicy entries in one meal are not two spicy meals.
        self.actual(-2,"breakfast",name="微辣菜")
        self.actual(-2,"breakfast",name="麻辣菜")
        self.actual(-2,"lunch",name="无辣椒炒菜")
        self.assertNotIn("spicy_frequency",self.alert_codes())
        self.actual(-2,"dinner",name="香辣菜")
        self.assertIn("spicy_frequency",self.alert_codes())
        day = self.stats()["days"][-3]
        self.assertEqual(day["assessment"]["spicy_meals"],2)

    def test_catalog_taste_and_explicit_skipped(self):
        store = self.client.app.state.store
        dish = next(d for d in store.dishes()[0] if d["flavor"]=="微辣")
        for offset in (-2,-1):
            for meal in ("breakfast","lunch"):
                r = self.client.post("/api/records",json={"eaten_on":self.day(offset),"meal":meal,"dish_id":dish["id"],"portions":1})
                self.assertEqual(r.status_code,201,r.text)
            self.actual(offset,"dinner",kind="skipped")
        self.assertTrue({"spicy_frequency","skipped_meal"} <= self.alert_codes())

    def test_underweight_profile_does_not_lower_energy_target(self):
        profile = self.client.get("/api/profile").json()
        profile["weight_kg"]=45
        profile["goal"]="maintain"
        baseline=calculate_targets(profile)
        reduced=calculate_targets(profile,"lose")
        self.assertEqual(reduced["energy_center"],baseline["energy_center"])
        self.assertEqual(reduced["goal"],"maintain")
