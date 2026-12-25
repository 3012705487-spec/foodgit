"""Integration tests for fixed-variable re-planning and automatic intake assessment."""
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient
from backend.api import create_app
from backend.config import Settings


class MealControls(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.client = self.enterContext(TestClient(create_app(
            self.root, settings=Settings(sql_backend="sqlite", deepseek_api_key="", chroma_enabled=False))))
        self.client.headers["Authorization"] = "Bearer " + self.login("demo", "food-demo")
        self.today = date.today().isoformat()

    def login(self, user, password):
        return self.client.post("/api/auth/login", json={"username": user, "password": password}).json()["token"]

    def request(self, method, route, data=None, expected=200, **kwargs):
        r = self.client.request(method, route, **({"json": data} if data is not None else {}), **kwargs)
        self.assertEqual(r.status_code, expected, r.text)
        return r.json() if expected != 204 else None

    def plan(self, message):
        return self.request("POST", "/api/plans", {"message": message}, 201)

    def replacement(self, p, meal, expected=201, **kwargs):
        return self.request("POST", f"/api/plans/{p['id']}/replace/{meal}", expected=expected, **kwargs)

    def test_replace_preserves_fixed_meals_and_snapshot(self):
        p = self.plan("清淡，全天不吃葱姜")
        # Replacement reuses the compiled request; no new intent parse.
        with patch("backend.agent.interpret", side_effect=AssertionError("unexpected parsing")):
            q = self.replacement(p, "lunch")
        old, new = ({m["meal"]:m for m in x["meals"]} for x in (p,q))
        self.assertEqual(old["breakfast"],new["breakfast"])
        self.assertEqual(old["dinner"],new["dinner"])
        self.assertNotEqual(old["lunch"]["dish_id"],new["lunch"]["dish_id"])
        self.assertEqual(q["targets"],p["targets"])
        self.assertEqual(q["replacement"]["from_plan_id"],p["id"])
        self.assertTrue(all(row["status"]=="met" for row in q["review"] if row["required"]))
        self.assertFalse({"葱","姜"} & {i["name"] for m in q["meals"] for i in m["ingredients"]})
        for k,total in q["totals"].items():
            self.assertAlmostEqual(total,sum(m["nutrients"][k] for m in q["meals"]),places=1)
        self.assertEqual(self.request("GET", "/api/plans/"+p["id"]),p)
        self.assertEqual(self.request("GET", "/api/plans/"+q["id"]),q)
        trace = self.request("GET","/api/plans/"+q["id"]+"/trace")
        self.assertEqual(trace["replacement"],q["replacement"])
        third = self.replacement(q,"lunch")
        self.assertNotEqual(third["meals"][1]["dish_id"],q["meals"][1]["dish_id"])

    def test_partial_plan_and_ownership(self):
        p = self.plan("早餐不安排，晚餐清淡")
        self.replacement(p,"breakfast",422)
        q = self.replacement(p,"dinner")
        self.assertEqual(q["skipped_meals"],["breakfast"])
        self.assertEqual(q["meals"][0],p["meals"][0])
        self.request("POST","/api/auth/register",{"username":"other2","display_name":"其他","password":"example-pass"},201)
        other = {"Authorization":"Bearer "+self.login("other2","example-pass")}
        self.replacement(p,"dinner",404,headers=other)
        self.assertEqual(self.request("GET","/api/plans/"+p["id"]),p)

    def test_replacement_cannot_break_exact_hard_requirement(self):
        # A single exact recipe required for this meal cannot be replaced by a different dish.
        p = self.plan("清淡")
        required = next(m for m in p["meals"] if m["meal"]=="lunch")
        original = self.client.app.state.store.plan(p["user_id"], p["id"])
        original["intent"]["meals"].setdefault("lunch",{})["require"] = [{"name":required["name"],
                                                     "ids":[],"dish_ids":[required["dish_id"]]}]
        from backend.agent import replace_plan_meal
        from backend.storage import Invalid
        with self.assertRaises(Invalid):
            replace_plan_meal(self.client.app.state.store,p["user_id"],original,"lunch")
        self.assertEqual(self.request("GET","/api/plans/"+p["id"]),p)

    def record_day(self, day, energy, meals=("breakfast", "lunch", "dinner")):
        rows=[]
        for meal in meals:
            rows.append(self.request("POST", "/api/records/actual", {
                "kind": "custom", "name": "测试餐食", "meal": meal,
                "eaten_on": day, "kcal": energy/3, "protein":energy*.18/4/3,
                "carbs":energy*.52/4/3, "fat":energy*.30/9/3,
            }, 201))
        return rows

    def test_existing_records_without_confirmation_restore_streak_and_replan_explanation(self):
        # Reproduce the upgrade case: an empty legacy table exists, but existing ordinary
        # records must count without any extra state.
        store = self.client.app.state.store
        with store.connection() as db:
            db.execute("""CREATE TABLE meal_completions(user_id INTEGER, eaten_on TEXT, meal TEXT,
                           PRIMARY KEY(user_id,eaten_on,meal))""")
        targets=self.request("GET","/api/targets")
        high=targets["ranges"]["kcal"]["max"]+180
        dates=[(date.today()-timedelta(days=i)).isoformat() for i in (2,1)]
        rows=[]
        for day in dates: rows.extend(self.record_day(day,high))
        stats=self.request("GET","/api/stats?days=7")
        self.assertTrue(all(d["assessment"]["complete"] for d in stats["days"] if d["date"] in dates))
        a=next(a for a in stats["insights"]["alerts"] if a["code"]=="kcal_high")
        self.assertEqual((a["days"],a["start"],a["end"]),(2,*dates))
        plan=self.plan("今天想多吃点，晚餐不吃葱姜")
        h=plan["history_adjustment"]
        self.assertEqual(h["days"],2)
        self.assertEqual(h["direction"],"high")
        self.assertIn("暂不采用",h["summary"])
        self.assertGreater(h["requested_energy_center"],h["applied_energy_center"])
        self.assertEqual(plan["targets"]["goal_source"],"recent_intake")
        self.assertEqual(set(plan["effective_intent"]["meals"]["dinner"]["excluded_names"]),{"葱","姜"})
        replacement=self.replacement(plan,"lunch")
        self.assertEqual(replacement["history_adjustment"],h)
        self.assertEqual(replacement["meals"][0],plan["meals"][0])
        self.assertEqual(replacement["meals"][2],plan["meals"][2])
        self.request("DELETE",f"/api/records/{rows[-1]['id']}?source=manual",expected=204)
        self.assertNotIn("kcal_high",{a["code"] for a in self.request("GET","/api/stats")["insights"]["alerts"]})
        self.assertNotIn("history_adjustment",self.plan("想多吃点"))

    def test_unrecorded_unknown_skipped_and_planned_food_distinct(self):
        target=self.request("GET","/api/targets")["energy_center"]
        day=self.today
        self.plan("清淡")
        s=self.request("GET","/api/stats?days=1")["days"][0]
        self.assertFalse(s["assessment"]["complete"])
        self.assertEqual(s["total"]["kcal"],0)
        self.record_day(day,target,("breakfast",))
        s=self.request("GET","/api/stats?days=1")["days"][0]
        self.assertFalse(s["assessment"]["complete"])
        self.assertFalse(any(i["code"].startswith("kcal_") for i in s["assessment"]["issues"]))
        self.request("POST","/api/records/actual",{"kind":"custom","name":"未知餐食","meal":"lunch","eaten_on":day},201)
        self.request("POST","/api/records/actual",{"kind":"skipped","meal":"dinner","eaten_on":day},201)
        s=self.request("GET","/api/stats?days=1")["days"][0]
        self.assertTrue(s["assessment"]["complete"])
        self.assertIn("kcal",s["assessment"]["unknown"])
        self.assertTrue(s["meals"]["dinner"]["skipped"])
        self.assertFalse(any(i["code"].startswith("kcal_") for i in s["assessment"]["issues"]))
