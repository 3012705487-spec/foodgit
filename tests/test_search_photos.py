"""Search ranking, safe degradation, and private meal photo lifecycle."""
import base64
from datetime import date
from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from backend.api import create_app
from backend.config import ROOT, Settings
from backend.dish_search import DishSearch, MODEL


def picture(color):
    buf = BytesIO()
    exif = Image.Exif()
    exif[0x010e] = "private metadata"
    Image.new("RGB", (1450, 725), color).save(buf, format="JPEG", exif=exif)
    return base64.b64encode(buf.getvalue()).decode()


class MemberCase(unittest.TestCase):
    chroma = False

    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        settings = Settings(sql_backend="sqlite", chroma_enabled=self.chroma)
        self.client = self.enterContext(TestClient(create_app(folder, settings)))
        self.auth = self.login("demo")
        self.today = date.today().isoformat()

    def login(self, username):
        r = self.client.post("/api/auth/login", json={"username": username, "password": "food-demo"})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": "Bearer " + r.json()["token"]}

    def req(self, method, path, code=200, **kw):
        response = self.client.request(method, "/api/" + path, headers=kw.pop("headers", self.auth), **kw)
        self.assertEqual(response.status_code, code, response.text[:300] if response.status_code != code else "")
        return response


class MealPhotoTests(MemberCase):
    def test_only_owner_can_view_and_edit(self):
        data = dict(kind="custom", name="红薯粥", meal="breakfast", eaten_on=self.today, photo_base64=picture("red"))
        key = self.req("POST", "records/actual", 201, json=data).json()["id"]
        link = f"records/{key}/photo?source=manual"
        row = self.req("GET", "records").json()["items"][0]
        self.assertTrue(row["has_photo"])
        self.assertNotIn("photo", row)
        self.assertNotIn("photo_base64", row)
        original = self.req("GET", link)
        self.assertIn("no-store", original.headers["cache-control"])
        image = Image.open(BytesIO(original.content))
        self.assertEqual((image.format, image.size), ("JPEG", (1280, 640)))
        self.assertFalse(image.getexif())
        self.req("POST", "auth/register", 201, json=dict(username="another", display_name="其他", password="food-demo"))
        other = self.login("another")
        self.req("GET", link, 404, headers=other)
        self.req("GET", link, 401, headers={})
        self.req("GET", link, 403, headers=self.login("admin"))
        self.req("PUT", f"records/{key}?source=manual", 404, headers=other, json=data)
        data.pop("photo_base64")
        self.req("PUT", f"records/{key}?source=manual", json=dict(data, grams=200))
        self.assertEqual(self.req("GET", link).content, original.content)
        self.req("PUT", f"records/{key}?source=manual", json=dict(data, photo_base64=picture("blue")))
        self.assertNotEqual(self.req("GET", link).content, original.content)
        self.req("PUT", f"records/{key}?source=manual", json=dict(data, photo_base64=None))
        self.req("GET", link, 404)
        self.assertFalse(self.req("GET", "records").json()["items"][0]["has_photo"])

    def test_photo_follows_source_change_and_disappears_on_skip_and_delete(self):
        common = dict(meal="lunch", eaten_on=self.today)
        saved = self.req("POST", "records", 201, json=dict(common, dish_id=1, portions=1, photo_base64=picture("white")))
        key = saved.json()["id"]
        before = self.req("GET", f"records/{key}/photo").content
        moved = self.req("PUT", f"records/{key}", json=dict(common, kind="custom", name="南瓜汤")).json()["id"]
        self.req("GET", f"records/{key}/photo", 404)
        link = f"records/{moved}/photo?source=manual"
        self.assertEqual(self.req("GET", link).content, before)
        self.req("PUT", f"records/{moved}?source=manual", json=dict(common, kind="skipped"))
        self.req("GET", link, 404)
        self.req("PUT", f"records/{moved}?source=manual", json=dict(common, kind="custom", name="新菜", photo_base64=picture("blue")))
        self.req("DELETE", f"records/{moved}?source=manual", 204)
        self.req("GET", link, 404)

    def test_bad_photos_never_create_partial_records(self):
        data = dict(meal="dinner", eaten_on=self.today)
        for invalid in ("%%%", "dGVzdA==", "YQ==" * 4, "A" * 6_990_509):
            self.req("POST", "records/actual", 422, json=dict(data, kind="custom", name="米饭", photo_base64=invalid))
        self.req("POST", "records/actual", 422, json=dict(data, kind="skipped", photo_base64=picture("red")))
        self.assertEqual(self.req("GET", "records").json()["total"], 0)

    def test_name_search_and_planning_survive_missing_model(self):
        search = self.client.app.state.dish_search = DishSearch(Path("."))
        with patch("backend.dish_search.LocalEncoder", side_effect=OSError("offline")) as encoder:
            exact = self.req("GET", "dishes", params={"q": "糙米饭"}).json()
            self.assertEqual(exact["search_mode"], "name")
            encoder.assert_not_called()
            with self.assertLogs("backend.dish_search", level="ERROR"):
                missing = self.req("GET", "dishes", params={"q": "想喝点热乎的"}).json()
            self.assertEqual(missing["search_mode"], "unavailable")
            self.assertEqual(search.status()["state"], "unavailable")
            self.req("POST", "plans", 201, json={"message": "早上想吃软糯点的"})
            encoder.assert_called_once()


@unittest.skipUnless(all((ROOT / "runtime/models" / MODEL / f).exists() for f in ("model.onnx", "tokenizer.json")),
                     "Run python scripts/setup_dish_search.py for the local vector integration test.")
class SearchIntegration(MemberCase):
    chroma = True

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"FOOD_CHROMA_IN_MEMORY": "1"}))
        super().setUp()

    def test_fuzzy_search_planning_and_catalog_refresh(self):
        search = self.client.app.state.dish_search
        catalog = self.client.app.state.store.dishes()[0]
        self.assertEqual(search.status()["count"], len(catalog))
        query = "早上想喝点稀的"
        first = self.req("GET", "dishes", params={"q": query, "size": 2}).json()
        second = self.req("GET", "dishes", params={"q": query, "size": 2, "page": 2}).json()
        self.assertEqual(first["search_mode"], "semantic")
        self.assertGreater(first["total"], 2)
        rows = first["items"] + second["items"]
        self.assertEqual(len({d["id"] for d in rows}), len(rows))
        self.assertTrue(all(d["meal"] == "breakfast" and "粥" in d["name"] for d in rows))
        self.assertFalse(self.req("GET", "dishes", params={"q": "花生过敏"}).json()["items"])
        self.assertFalse(self.req("GET", "dishes", params={"q": "火星轮胎"}).json()["items"])
        self.assertFalse(search.search(catalog, "帮我安排一日三餐"))
        self.assertFalse(search.search(catalog, "避免海鲜"))
        vegetarian = search.search(catalog, "想吃点素的")
        self.assertTrue(vegetarian)
        self.assertFalse(any(i["category"] in {"meat", "seafood"} for dish in vegetarian for i in dish["ingredients"]))
        mild = self.req("GET", "dishes", params={"q": "想吃清爽点的", "meal": "lunch"}).json()["items"]
        self.assertTrue(mild and all(d["meal"] == "lunch" and d["flavor"] == "清淡" for d in mild))
        plan = self.req("POST", "plans", 201, json={"message": "早餐想吃点软糯好嚼的，花生过敏"}).json()
        self.assertIn("search_dishes", plan["tools"])
        self.assertTrue(plan["intent"]["meals"]["breakfast"]["semantic_preferences"])
        self.assertFalse(any(i["name"] == "花生" for dish in plan["meals"] for i in dish["ingredients"]))
        edited = dict(catalog[0], description="改为清蒸", meal="dinner")
        search.search([edited, *catalog[1:-1]])
        record = search.collection.get(ids=[str(edited["id"])])
        self.assertIn("改为清蒸", record["documents"][0])
        self.assertEqual(record["metadatas"][0]["meal"], "dinner")
        self.assertEqual(search.collection.count(), len(catalog) - 1)
        self.assertFalse(search.collection.get(ids=[str(catalog[-1]["id"])])["ids"])
        search.search(catalog)
        self.assertEqual(search.collection.count(), len(catalog))
