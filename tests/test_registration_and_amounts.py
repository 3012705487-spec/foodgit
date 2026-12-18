"""Public member registration, human units and conservative nutrition estimates."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from types import SimpleNamespace
from fastapi.testclient import TestClient
from backend.api import create_app
from backend.config import Settings
from backend.intake_estimate import local_estimate, estimate_record, FIELDS
from backend.storage import Store

class RegistrationAndAmounts(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.client = self.enterContext(TestClient(create_app(self.folder,
            settings=Settings(sql_backend="sqlite", mongo_uri=None, deepseek_api_key=""))))
        self.store = self.client.app.state.store
        self.member = self.login("demo", "food-demo")
        self.today = date.today().isoformat()
        self.dish = self.store.dishes()[0][0]

    def login(self, username, password):
        r = self.client.post("/api/auth/login", json={"username":username,"password":password})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization":"Bearer " + r.json()["token"]}

    def request(self, method, path, data=None, status=200, auth=None):
        r = self.client.request(method, path, headers=auth or self.member,
                                **({"json":data} if data is not None else {}))
        self.assertEqual(r.status_code, status, r.text)
        return r.json() if status != 204 else None

    def actual(self, kind, **kwargs):
        return {"kind":kind,"eaten_on":self.today,"meal":"breakfast",**kwargs}

    def rows(self, auth=None):
        return self.request("GET", "/api/records", auth=auth)["items"]

    def test_register_login_duplicate_and_role_rejection(self):
        data = {"username":"new-person","display_name":"新用户","password":"register123"}
        r = self.client.post("/api/auth/register", json={**data,"role":"admin"})
        self.assertEqual(r.status_code,422)
        self.assertEqual(self.client.post("/api/auth/register",json={**data,"password":"abc"}).status_code,422)
        self.assertEqual(self.client.post("/api/auth/register",json=data).status_code,201)
        self.assertEqual(self.client.post("/api/auth/register",json=data).status_code,422)
        auth = self.login(data["username"],data["password"])
        self.assertEqual(self.request("GET","/api/me",auth=auth)["role"],"member")
        self.assertEqual(self.request("GET","/api/profile",auth=auth)["display_name"],"新用户")
        self.request("GET","/api/users",status=403,auth=auth)
        self.assertEqual(self.rows(auth),[])
        with self.store.connection() as db:
            row=db.execute("SELECT password_hash FROM users WHERE username=?", (data["username"],)).fetchone()
            self.assertNotIn(data["password"],row["password_hash"])

    def test_catalog_half_and_two_bowl_and_saved_snapshot(self):
        dish=self.dish
        payload={"dish_id":dish["id"],"meal":"breakfast","eaten_on":self.today,"quantity":"half:碗"}
        self.request("POST","/api/records",payload,status=201)
        row=self.rows()[0]
        self.assertEqual(row["amount_note"],"半碗")
        self.assertAlmostEqual(row["grams"],dish["grams"]*.5)
        self.assertAlmostEqual(row["kcal"],dish["kcal"]*.5)
        self.request("POST","/api/records",{**payload,"quantity":"0.8:碗"},status=422)
        self.request("POST","/api/records",{**payload,"portions":1},status=422)
        # Editing the recipe afterwards must not change the recorded nutrition baseline.
        original = dict(name=dish["name"],meal=dish["meal"],flavor=dish["flavor"],description=dish["description"],
            ingredients=[{"id":item["id"],"grams":int(item["grams"]*2)} for item in dish["ingredients"]])
        self.assertTrue(self.store.update_dish(dish["id"], original))
        self.request("PUT",f"/api/records/{row['id']}",self.actual("catalog",dish_id=dish["id"],quantity="two:碗"))
        changed=self.rows()[0]
        self.assertEqual(changed["amount_note"],"两碗")
        self.assertAlmostEqual(changed["grams"],dish["grams"]*2)
        self.assertAlmostEqual(changed["kcal"],dish["kcal"]*2)
        self.assertAlmostEqual(self.request("GET","/api/stats")["totals"]["kcal"],round(changed["kcal"],1))

    def test_catalog_actual_and_plan_quantity(self):
        plan=self.request("POST","/api/plans",{"message":"早餐想吃鸡蛋"},201)
        meal=next(x for x in plan["meals"] if x["meal"]=="breakfast")
        data={"dish_id":meal["dish_id"],"meal":"breakfast","eaten_on":self.today,
              "plan_id":plan["id"],"plan_meal":"breakfast","quantity":"half:份"}
        self.request("POST","/api/records",data,201)
        row=self.rows()[0]
        scale=.5/meal["portions"]
        self.assertAlmostEqual(row["kcal"],meal["nutrients"]["kcal"]*scale)
        self.assertAlmostEqual(row["grams"],meal["grams"]*scale)
        self.request("POST","/api/records/actual",self.actual("catalog",dish_id=self.dish["id"],quantity="two:盘"),201)
        record=next(x for x in self.rows() if x["amount_note"]=="两盘")
        self.assertAlmostEqual(record["grams"],2*self.dish["grams"])
        self.request("POST","/api/records/actual",self.actual("catalog",dish_id=self.dish["id"],quantity="half:碗",grams=120),422)

    def test_manual_local_estimates_and_explicit_fields(self):
        result=self.request("POST","/api/records/actual",
            self.actual("custom",name="一碗米饭、两个鸡蛋",estimate_missing=True),201)
        row=self.rows()[0]
        self.assertEqual(row["grams"],250)
        self.assertGreater(row["kcal"],0)
        self.assertEqual(set(row["estimate"]["fields"]),set(FIELDS))
        self.assertEqual(self.request("GET","/api/stats")["estimated_records"],1)
        self.request("PUT",f"/api/records/{result['id']}?source=manual",
            self.actual("custom",name=row["dish_name"],grams=row["grams"],kcal=333,
                        protein=row["protein"],carbs=row["carbs"],fat=row["fat"]))
        changed=self.rows()[0]
        self.assertEqual(changed["kcal"],333)
        self.assertNotIn("kcal",changed["estimate"]["fields"])
        self.request("POST","/api/records/actual",
            self.actual("custom",name="米饭",amount_note="半碗",grams=100,kcal=123,estimate_missing=True),201)
        item=next(x for x in self.rows() if x["dish_name"]=="米饭")
        self.assertEqual(item["grams"],100)
        self.assertEqual(item["kcal"],123)
        self.assertNotIn("grams",item["estimate"]["fields"])
        self.assertAlmostEqual(item["carbs"],28)
        self.request("POST","/api/records/actual",self.actual("custom",name="不知道",estimate_missing=True),201)
        item=next(x for x in self.rows() if x["dish_name"]=="不知道")
        self.assertIsNone(item["kcal"])
        self.assertIsNone(item["estimate"])
        self.request("POST","/api/records/actual",self.actual("skipped",estimate_missing=True),422)

    def test_optional_online_fallback_validation(self):
        record=dict(kind="custom",name="地方特色炒饼",amount_note="一盘",estimate_missing=True,
                    **dict.fromkeys(FIELDS))
        fake=SimpleNamespace(estimate_intake=lambda _:{"grams":250,"protein":15,"carbs":60,"fat":20})
        result=estimate_record(record,self.store,fake)
        self.assertEqual(result["grams"],250)
        self.assertEqual(result["kcal"],480)
        self.assertEqual(result["_estimate"]["source"],"DeepSeek参考")
        for response in [None,{"grams":100,"protein":200,"carbs":0,"fat":0},
                         {"grams":100,"protein":float("nan"),"carbs":0,"fat":0},
                         {"grams":100,"protein":1,"carbs":1,"fat":True}]:
            self.assertEqual(estimate_record(record,self.store,SimpleNamespace(estimate_intake=lambda _:response)),record)

    def test_upgrade_old_data_and_delete_metadata(self):
        self.request("POST","/api/records",{"dish_id":self.dish["id"],"meal":"breakfast","eaten_on":self.today,"portions":1},201)
        row=self.rows()[0]
        with self.store.connection() as db:
            db.execute("DROP TABLE catalog_intake_amounts")
            db.execute("DROP TABLE manual_intake_estimates")
        self.store.initialize()
        self.assertAlmostEqual(self.rows()[0]["kcal"],row["kcal"])
        self.request("PUT",f"/api/records/{row['id']}",self.actual("catalog",dish_id=self.dish["id"],quantity="half:碗"))
        self.request("DELETE",f"/api/records/{row['id']}",status=204)
        with self.store.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) n FROM catalog_intake_amounts").fetchone()["n"],0)
