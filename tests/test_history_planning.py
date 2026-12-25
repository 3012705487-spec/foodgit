"""Verify actual-record-aware plans without compensatory energy targeting."""
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fastapi.testclient import TestClient
from backend.api import create_app
from backend.config import Settings
from backend.nutrition import calculate_targets


class HistoryPlanning(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.client = self.enterContext(TestClient(create_app(
            Path(folder), settings=Settings(sql_backend="sqlite", deepseek_api_key="", chroma_enabled=False))))
        login = self.client.post("/api/auth/login", json={"username": "demo", "password": "food-demo"}).json()
        self.client.headers["Authorization"] = "Bearer " + login["token"]
        self.profile = self.client.get("/api/profile").json()
        self.reference = self.client.get("/api/targets").json()

    def register(self, offset, energy, *, protein=None, full=True):
        records = []
        for meal in ("breakfast", "lunch", "dinner") if full else ("breakfast", "lunch"):
            response = self.client.post("/api/records/actual", json={
                "kind": "custom", "name":"测试餐食", "meal":meal,
                "eaten_on":(date.today()+timedelta(days=offset)).isoformat(),
                "kcal":energy/3, "protein":(protein/3 if protein is not None else energy*.18/4/3),
                "carbs":energy*.52/4/3, "fat":energy*.30/9/3,
            })
            self.assertEqual(response.status_code, 201, response.text)
            records.append(response.json())
        return records

    def high(self): return self.reference["ranges"]["kcal"]["max"] + 180
    def low(self): return self.reference["ranges"]["kcal"]["min"] - 150

    def plan(self, message, status=201):
        response = self.client.post("/api/plans",json={"message":message})
        self.assertEqual(response.status_code,status,response.text)
        return response.json()

    def test_high_streak_defers_extra_daily_intake_and_persists_reason(self):
        self.register(-2,self.high())
        self.register(-1,self.high())
        p=self.plan("今天想多吃点，晚餐不吃葱姜")
        a=p["history_adjustment"]
        self.assertEqual((a["direction"],a["days"]),("high",2))
        self.assertIn("portion",a["changes"])
        self.assertGreater(a["requested_energy_center"],a["applied_energy_center"])
        self.assertEqual(a["applied_energy_center"],self.reference["energy_center"])
        self.assertEqual(p["intent"]["portion_size"],"larger")
        self.assertIsNone(p["effective_intent"]["portion_size"])
        self.assertEqual(p["targets"]["goal_source"],"recent_intake")
        self.assertEqual(set(p["effective_intent"]["meals"]["dinner"]["excluded_names"]),{"葱","姜"})
        self.assertTrue(any(r["status"]=="unmet" and not r["required"] for r in p["review"]))
        actual=p["totals"]["kcal"]
        self.assertTrue(p["targets"]["ranges"]["kcal"]["min"]<=actual<=p["targets"]["ranges"]["kcal"]["max"])
        self.assertEqual(self.client.get("/api/profile").json()["goal"],self.profile["goal"])
        saved=self.client.get("/api/plans/"+p["id"]).json()
        self.assertEqual(saved["history_adjustment"],a)
        trace=self.client.get("/api/plans/"+p["id"]+"/trace").json()
        self.assertEqual(trace["history_adjustment"],a)

    def test_low_streak_defers_reduced_goal_and_uses_regular_reference(self):
        self.register(-2,self.low()); self.register(-1,self.low())
        p=self.plan("我在减脂，清淡")
        a=p["history_adjustment"]
        self.assertEqual(a["direction"],"low")
        self.assertIn("goal",a["changes"])
        self.assertEqual(p["intent"]["goal"],"lose")
        self.assertEqual(p["effective_intent"]["goal"],"maintain")
        self.assertEqual(p["targets"]["energy_center"],calculate_targets(self.profile,"maintain")["energy_center"])
        self.assertGreater(a["applied_energy_center"],a["requested_energy_center"])
        self.assertEqual(p["intent"]["requested_flavor"],"清淡")
        self.assertEqual(p["effective_intent"]["requested_flavor"],"清淡")

    def test_gap_and_partial_days_do_not_trigger_adjustment(self):
        self.register(-3,self.high()); self.register(-1,self.high())
        self.register(0,self.high(),full=False)
        p=self.plan("今天想多吃点")
        self.assertNotIn("history_adjustment",p)
        self.assertGreater(p["targets"]["energy_center"],self.reference["energy_center"])

    def test_no_override_when_request_does_not_intensify_observed_direction(self):
        self.register(-2,self.high()); self.register(-1,self.high())
        p=self.plan("清淡")
        self.assertNotIn("history_adjustment",p)
        self.assertEqual(p["targets"]["energy_center"],self.reference["energy_center"])

    def test_deleting_actual_record_removes_streak_and_adjustment(self):
        self.register(-2,self.high()); rows=self.register(-1,self.high())
        self.assertIn("history_adjustment",self.plan("想多吃点"))
        row=rows[0]
        self.assertEqual(self.client.delete(f"/api/records/{row['id']}?source=manual").status_code,204)
        p=self.plan("想多吃点")
        self.assertNotIn("history_adjustment",p)
        self.assertGreater(p["targets"]["energy_center"],self.reference["energy_center"])

    def test_repeated_low_and_incompatible_hard_limit_requires_confirmation(self):
        self.register(-2,self.low()); self.register(-1,self.low())
        low_max=int(self.reference["ranges"]["kcal"]["min"]-10)
        result=self.plan(f"全天能量不超过{low_max}大卡",422)
        self.assertIn("近期连续 2 天",result["detail"])
        self.assertIn("明确",result["detail"])
        # A user's non-conflicting explicit ingredient restriction still remains hard.
        p=self.plan("全天不吃花生，想少吃点")
        self.assertEqual(p["history_adjustment"]["direction"],"low")
        self.assertIn("花生",p["effective_intent"]["excluded_names"])

    def test_repeated_macro_deviation_defers_only_related_soft_preference(self):
        energy=self.reference["energy_center"]
        protein=self.reference["ranges"]["protein"]["max"]+30
        self.register(-2,energy,protein=protein); self.register(-1,energy,protein=protein)
        p=self.plan("高蛋白，午餐不吃葱姜")
        a=p["history_adjustment"]
        self.assertIn("high_protein",a["changes"])
        self.assertIn("protein_high",[c["code"] for c in a["causes"]])
        self.assertTrue(p["intent"]["high_protein"])
        self.assertFalse(p["effective_intent"]["high_protein"])
        self.assertEqual(a["applied_energy_center"],a["requested_energy_center"])
        self.assertEqual(set(p["effective_intent"]["meals"]["lunch"]["excluded_names"]),{"葱","姜"})

    def test_single_meal_portion_adjustment_keeps_daily_target(self):
        self.register(-2,self.high()); self.register(-1,self.high())
        p=self.plan("午餐想多吃点")
        self.assertNotIn("history_adjustment",p)
        self.assertEqual(p["targets"]["energy_center"],self.reference["energy_center"])
        self.assertEqual(p["intent"]["meals"]["lunch"]["portion_size"],"larger")
