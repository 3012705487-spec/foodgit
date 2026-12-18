from contextlib import contextmanager
from datetime import date
import hashlib
import json
import secrets
import sqlite3
import time
from pathlib import Path

from .seed import DISHES, INGREDIENTS
from .seed_catalog import DISHES as CATALOG_DISHES
from .seed_expansion import DISHES as ADDITIONAL_DISHES
from .seed_expansion import INGREDIENTS as ADDITIONAL_INGREDIENTS


MEALS = ("breakfast", "lunch", "dinner")
NUTRIENTS = ("kcal", "protein", "carbs", "fat")


class Invalid(ValueError):
    pass


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    key = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    return f"{salt}:{key.hex()}"


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Store:
    kind = "sqlite"
    integrity_error = sqlite3.IntegrityError
    unlimited = -1

    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=3)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA busy_timeout = 3000")
        try:
            with db:
                yield db
        finally:
            db.close()

    def initialize(self, seed=True):
        with self.connection() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
            if seed:
                db.execute("BEGIN IMMEDIATE")
                self.seed(db)

    def seed(self, db):
        ingredient_ids = {row["name"]: row["id"] for row in db.execute("SELECT id, name FROM ingredients")}
        for name, *values in INGREDIENTS + ADDITIONAL_INGREDIENTS:
            if name not in ingredient_ids:
                ingredient_ids[name] = db.execute(
                    """INSERT INTO ingredients(name, category, protein_100g, carbs_100g, fat_100g)
                       VALUES (?, ?, ?, ?, ?)""",
                    (name, *values),
                ).lastrowid

        old_recipes = [
            (name, meal, flavor, description, {INGREDIENTS[key - 1][0]: grams for key, grams in recipe.items()})
            for name, meal, flavor, description, recipe in DISHES
        ]
        existing_dishes = {row["name"] for row in db.execute("SELECT name FROM dishes")}
        for name, meal, flavor, description, recipe in old_recipes + ADDITIONAL_DISHES + CATALOG_DISHES:
            if name in existing_dishes:
                continue
            dish_id = db.execute(
                "INSERT INTO dishes(name, meal, flavor, description) VALUES (?, ?, ?, ?)",
                (name, meal, flavor, description),
            ).lastrowid
            db.executemany("INSERT INTO dish_ingredients VALUES (?, ?, ?)", [
                (dish_id, ingredient_ids[ingredient], grams) for ingredient, grams in recipe.items()
            ])

        if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            return
        for username, role, name in [
            ("demo", "member", "小禾"), ("admin", "admin", "菜库管理员"),
        ]:
            user_id = db.execute("INSERT INTO users(username, password_hash, role) VALUES (?, ?, ?)",
                                 (username, password_hash("food-demo"), role)).lastrowid
            db.execute("INSERT INTO profiles VALUES (?, ?, 26, 'female', 165, 61, 'light', 'maintain', '清淡')",
                       (user_id, name))

    def login(self, username, password):
        with self.connection() as db:
            row = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
            if not row or not secrets.compare_digest(row["password_hash"], password_hash(
                password, row["password_hash"].split(":")[0]
            )):
                return None
            now = int(time.time())
            token = secrets.token_urlsafe(32)
            db.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
            db.execute("INSERT INTO sessions VALUES (?, ?, ?)", (token_hash(token), row["id"], now + 86400))
            return token

    def user(self, token):
        with self.connection() as db:
            row = db.execute(
                """SELECT users.id, username, role FROM sessions JOIN users ON users.id = sessions.user_id
                   WHERE token_hash = ? AND expires > ?""", (token_hash(token), int(time.time())),
            ).fetchone()
            return dict(row) if row else None

    def logout(self, token):
        with self.connection() as db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))

    def profile(self, user_id):
        with self.connection() as db:
            row = dict(db.execute("SELECT * FROM profiles WHERE user_id = ?", (user_id,)).fetchone())
            row.pop("user_id")
            row["excluded_ingredients"] = [
                r["ingredient_id"] for r in db.execute("SELECT ingredient_id FROM profile_exclusions WHERE user_id = ?", (user_id,))
            ]
            return row

    def save_profile(self, user_id, profile):
        exclusions = set(profile["excluded_ingredients"])
        self.validate_ingredients(exclusions)
        with self.connection() as db:
            db.execute(
                """UPDATE profiles SET display_name=?, age=?, sex=?, height_cm=?,
                   weight_kg=?, activity=?, goal=?, preferred_flavor=?
                   WHERE user_id=?""",
                (*[profile[key] for key in ("display_name", "age", "sex", "height_cm", "weight_kg",
                                           "activity", "goal", "preferred_flavor")], user_id),
            )
            db.execute("DELETE FROM profile_exclusions WHERE user_id = ?", (user_id,))
            db.executemany("INSERT INTO profile_exclusions VALUES (?, ?)", [(user_id, key) for key in exclusions])

    def ingredients(self):
        with self.connection() as db:
            return [dict(row) for row in db.execute("SELECT * FROM ingredients ORDER BY id")]

    def validate_ingredients(self, ids):
        if set(ids) - {i["id"] for i in self.ingredients()}:
            raise Invalid("包含未知食材，请从食材列表选择。")

    def dishes(self, meal=None, query="", page=1, size=None):
        with self.connection() as db:
            filters = "WHERE (? IS NULL OR d.meal = ?) AND instr(d.name, ?) > 0"
            params = (meal, meal, query)
            count = db.execute(f"SELECT count(*) AS total FROM dishes d {filters}", params).fetchone()["total"]
            rows = db.execute(
                f"""SELECT d.*, n.grams, n.kcal, n.protein, n.carbs, n.fat
                    FROM dishes d JOIN dish_nutrition n ON d.id = n.dish_id
                    {filters} ORDER BY d.id LIMIT ? OFFSET ?""",
                (*params, size if size is not None else self.unlimited, (page - 1) * (size or 0)),
            ).fetchall()
            items = {row["id"]: dict(row, ingredients=[]) for row in rows}
            if items:
                # Use page IDs to avoid a per-dish lookup and MySQL 5.7's LIMIT/IN restriction.
                placeholders = ",".join("?" for _ in items)
                links = db.execute(
                    f"""SELECT di.dish_id, i.id, i.name, i.category, di.grams
                        FROM dish_ingredients di JOIN ingredients i ON di.ingredient_id=i.id
                        WHERE di.dish_id IN ({placeholders}) ORDER BY i.id""", tuple(items),
                )
                for link in links:
                    items[link["dish_id"]]["ingredients"].append({
                        key: link[key] for key in ("id", "name", "category", "grams")
                    })
            for item in items.values():
                key = item.pop("image_key")
                item["image_url"] = f"/images/{key}" if key else None
            return list(items.values()), count

    def create_dish(self, dish):
        ids = [i["id"] for i in dish["ingredients"]]
        self.validate_ingredients(ids)
        if len(set(ids)) != len(ids):
            raise Invalid("同一道菜不能重复选择食材，请合并用量。")
        if sum(i["grams"] for i in dish["ingredients"]) > 1500:
            raise Invalid("一道菜的单份总重量不能超过 1500 克。")
        try:
            with self.connection() as db:
                dish_id = db.execute(
                    "INSERT INTO dishes(name, meal, flavor, description) VALUES (?, ?, ?, ?)",
                    (dish["name"], dish["meal"], dish["flavor"], dish["description"]),
                ).lastrowid
                db.executemany("INSERT INTO dish_ingredients VALUES (?, ?, ?)", [
                    (dish_id, i["id"], i["grams"]) for i in dish["ingredients"]
                ])
                return dish_id
        except self.integrity_error as exc:
            raise Invalid("菜品名称已存在。") from exc

    def set_image(self, dish_id, key):
        with self.connection() as db:
            return bool(db.execute("UPDATE dishes SET image_key=? WHERE id=?", (key, dish_id)).rowcount)

    def records(self, user_id, page, size):
        with self.connection() as db:
            count = db.execute("SELECT count(*) AS total FROM intake_records WHERE user_id=?", (user_id,)).fetchone()["total"]
            rows = db.execute(
                """SELECT r.id, r.dish_id, r.dish_name, r.eaten_on, r.meal, r.portions,
                          n.grams * r.portions AS grams, r.kcal, r.protein, r.carbs, r.fat
                   FROM intake_records r JOIN dish_nutrition n ON n.dish_id=r.dish_id
                   WHERE r.user_id=? ORDER BY r.eaten_on DESC, r.id DESC LIMIT ? OFFSET ?""",
                (user_id, size, (page - 1) * size),
            )
            return [dict(r) for r in rows], count

    def log_meal(self, user_id, record):
        if record["eaten_on"] > date.today():
            raise Invalid("不能记录未来的就餐日期。")
        with self.connection() as db:
            cursor = db.execute(
                """INSERT INTO intake_records(user_id, dish_id, dish_name, eaten_on, meal, portions, kcal, protein, carbs, fat)
                   SELECT ?, d.id, d.name, ?, ?, ?, n.kcal*?,
                          n.protein*?, n.carbs*?, n.fat*?
                   FROM dishes d JOIN dish_nutrition n ON n.dish_id = d.id WHERE d.id = ?""",
                (user_id, record["eaten_on"].isoformat(), record["meal"],
                 *([record["portions"]] * 5), record["dish_id"]),
            )
            if not cursor.rowcount:
                raise Invalid("菜品不存在。")
            return cursor.lastrowid

    def delete_record(self, user_id, record_id):
        with self.connection() as db:
            return bool(db.execute("DELETE FROM intake_records WHERE user_id=? AND id=?", (user_id, record_id)).rowcount)

    def recent_dishes(self, user_id, start, end):
        with self.connection() as db:
            return {row["dish_id"]: row["total"] for row in db.execute(
                """SELECT dish_id, COUNT(*) AS total FROM intake_records WHERE user_id=? AND eaten_on BETWEEN ? AND ?
                   GROUP BY dish_id""", (user_id, start, end),
            ).fetchall()}

    def daily_meals(self, user_id, start, end):
        with self.connection() as db:
            rows = db.execute(
                """SELECT eaten_on, meal, entries, kcal, protein, carbs, fat FROM intake_daily_meals
                   WHERE user_id=? AND eaten_on BETWEEN ? AND ? ORDER BY eaten_on""",
                (user_id, start, end),
            )
            return [dict(row) for row in rows]

    def save_plan(self, doc):
        with self.connection() as db:
            self.insert_plan(db, doc)
        return doc

    def insert_plan(self, db, doc):
        from .documents import agent_document

        # The plan, its meal relations and the pending document write commit together.
        db.execute(
            """INSERT INTO plans(id, user_id, created_at, request, status, kcal, protein, carbs, fat, snapshot)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (doc["id"], doc["user_id"], doc["created_at"], doc["request"], doc["status"],
             *[doc["totals"][key] for key in NUTRIENTS], json.dumps(doc, ensure_ascii=False)),
        )
        db.executemany(
            """INSERT INTO plan_meals(plan_id, meal, dish_id, portions, grams, kcal, protein, carbs, fat)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [(doc["id"], meal["meal"], meal["dish_id"], meal["portions"], meal["grams"],
              *[meal["nutrients"][key] for key in NUTRIENTS]) for meal in doc["meals"]],
        )
        db.execute("INSERT INTO document_outbox(plan_id, payload) VALUES (?, ?)",
                   (doc["id"], json.dumps(agent_document(doc), ensure_ascii=False)))

    def plan(self, user_id, plan_id):
        with self.connection() as db:
            row = db.execute("SELECT snapshot FROM plans WHERE id=? AND user_id=?", (plan_id, user_id)).fetchone()
            return json.loads(row["snapshot"]) if row else None

    def plans(self, user_id, offset, limit):
        with self.connection() as db:
            total = db.execute("SELECT COUNT(*) AS total FROM plans WHERE user_id=?", (user_id,)).fetchone()["total"]
            rows = db.execute(
                """SELECT id, created_at, request, status, kcal, protein, carbs, fat FROM plans WHERE user_id=?
                   ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?""", (user_id, limit, offset),
            ).fetchall()
            return [
                {**{key: row[key] for key in ("id", "created_at", "request", "status")},
                 "totals": {key: row[key] for key in NUTRIENTS}}
                for row in rows
            ], total

    def pending_documents(self, limit=20):
        with self.connection() as db:
            rows = db.execute("SELECT payload FROM document_outbox WHERE delivered=0 ORDER BY plan_id LIMIT ?",
                              (limit,)).fetchall()
            return [json.loads(row["payload"]) for row in rows]

    def mark_delivered(self, plan_id):
        with self.connection() as db:
            db.execute("UPDATE document_outbox SET delivered=1 WHERE plan_id=?", (plan_id,))

    def pending_count(self):
        with self.connection() as db:
            return db.execute("SELECT COUNT(*) AS total FROM document_outbox WHERE delivered=0").fetchone()["total"]

    def ping(self):
        with self.connection() as db:
            db.execute("SELECT 1").fetchone()
