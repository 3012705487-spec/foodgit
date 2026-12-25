from contextlib import contextmanager
from datetime import date
import hashlib
import json
import secrets
import sqlite3
import time
from pathlib import Path

from .intake_estimate import QUANTITIES, FIELDS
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
            self._upgrade_sqlite_roles(db)
            db.execute("BEGIN IMMEDIATE")
            self.upgrade(db)
            if seed:
                self.seed(db)

    def _upgrade_sqlite_roles(self, db):
        # SQLite needs a table rebuild to replace the role CHECK. Disable FK
        # actions on this connection only so DROP does not cascade to profiles.
        db.execute("PRAGMA foreign_keys = OFF")
        db.execute("BEGIN IMMEDIATE")
        schema = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'").fetchone()["sql"]
        if "'admin'" in schema:
            db.execute("""CREATE TABLE users_new (
                id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('member', 'dish_admin', 'user_admin')))""")
            db.execute("""INSERT INTO users_new (id, username, password_hash, role)
                          SELECT id, username, password_hash,
                                 CASE WHEN role='admin' THEN 'dish_admin' ELSE role END FROM users""")
            db.execute("DROP TABLE users")
            db.execute("ALTER TABLE users_new RENAME TO users")
            self.finish_admin_split(db)
            if db.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("账号升级后外键检查失败，已回滚。")
        db.commit()
        db.execute("PRAGMA foreign_keys = ON")

    @staticmethod
    def finish_admin_split(db):
        # Only called during the legacy role migration, never on a normal restart.
        db.execute("DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE role='dish_admin')")
        if db.execute("SELECT 1 FROM users WHERE role='user_admin' LIMIT 1").fetchone():
            return
        original = db.execute("""SELECT u.id FROM users u LEFT JOIN disabled_users d ON d.user_id=u.id
                                 WHERE u.role='dish_admin' AND d.user_id IS NULL ORDER BY u.id LIMIT 1""").fetchone()
        if not original:
            return
        # Never elevate a registered member or introduce a known demo password.
        username = "user_admin"
        suffix = 2
        while db.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
            username = f"user_admin_{suffix}"
            suffix += 1
        user_id = db.execute("""INSERT INTO users(username, password_hash, role)
                                SELECT ?, password_hash, 'user_admin' FROM users WHERE id=?""",
                             (username, original["id"])).lastrowid
        db.execute("INSERT INTO profiles VALUES (?, '用户管理员', 26, 'female', 165, 61, 'light', 'maintain', '清淡')",
                   (user_id,))

    def upgrade(self, db):
        for table in ("intake_records", "manual_intake_records"):
            if self.kind == "mysql":
                if not db.execute(f"SHOW COLUMNS FROM {table} LIKE 'photo'").fetchone():
                    db.execute(f"ALTER TABLE {table} ADD COLUMN photo MEDIUMBLOB")
            elif not any(col["name"] == "photo" for col in db.execute(f"PRAGMA table_info({table})")):
                db.execute(f"ALTER TABLE {table} ADD COLUMN photo BLOB")
        # Existing records predate recipe editing. Snapshot their best available
        # weight once, before any admin edits; the saved nutrient values stay intact.
        db.execute("""INSERT INTO intake_record_weights(record_id, grams)
                      SELECT r.id, n.grams * r.portions FROM intake_records r
                      JOIN dish_nutrition n ON n.dish_id=r.dish_id
                      LEFT JOIN intake_record_weights w ON w.record_id=r.id
                      WHERE w.record_id IS NULL""")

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
        existing_dishes = {row["name"]: row["id"] for row in db.execute("SELECT id, name FROM dishes")}
        seeded = {row["seed_name"] for row in db.execute("SELECT seed_name FROM seed_recipes")}
        mapped = {row["dish_id"] for row in db.execute("SELECT dish_id FROM seed_recipes")}
        for name, meal, flavor, description, recipe in old_recipes + ADDITIONAL_DISHES + CATALOG_DISHES:
            if name in seeded:
                continue
            if name in existing_dishes:
                if existing_dishes[name] not in mapped:
                    db.execute("INSERT INTO seed_recipes VALUES (?, ?)", (name, existing_dishes[name]))
                continue
            dish_id = db.execute(
                "INSERT INTO dishes(name, meal, flavor, description) VALUES (?, ?, ?, ?)",
                (name, meal, flavor, description),
            ).lastrowid
            db.executemany("INSERT INTO dish_ingredients VALUES (?, ?, ?)", [
                (dish_id, ingredient_ids[ingredient], grams) for ingredient, grams in recipe.items()
            ])
            db.execute("INSERT INTO seed_recipes VALUES (?, ?)", (name, dish_id))

        if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            return
        for username, role, name in [
            ("demo", "member", "小禾"), ("admin", "dish_admin", "菜品管理员"),
            ("user_admin", "user_admin", "用户管理员"),
        ]:
            user_id = db.execute("INSERT INTO users(username, password_hash, role) VALUES (?, ?, ?)",
                                 (username, password_hash("food-demo"), role)).lastrowid
            db.execute("INSERT INTO profiles VALUES (?, ?, 26, 'female', 165, 61, 'light', 'maintain', '清淡')",
                       (user_id, name))

    def login(self, username, password):
        with self.connection() as db:
            row = db.execute("""SELECT u.* FROM users u LEFT JOIN disabled_users d ON d.user_id=u.id
                               WHERE u.username=? AND d.user_id IS NULL""", (username,)).fetchone()
            if not row or not secrets.compare_digest(row["password_hash"], password_hash(
                password, row["password_hash"].split(":")[0]
            )):
                return None
            now = int(time.time())
            token = secrets.token_urlsafe(32)
            db.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
            # Do not issue a session if the account changed during password verification.
            created = db.execute("""INSERT INTO sessions(token_hash, user_id, expires)
                                    SELECT ?, u.id, ? FROM users u LEFT JOIN disabled_users d ON d.user_id=u.id
                                    WHERE u.id=? AND u.password_hash=? AND u.role=? AND d.user_id IS NULL""",
                                 (token_hash(token), now + 86400, row["id"], row["password_hash"], row["role"]))
            return token if created.rowcount == 1 else None

    def user(self, token):
        with self.connection() as db:
            row = db.execute(
                """SELECT users.id, username, role FROM sessions JOIN users ON users.id = sessions.user_id
                   LEFT JOIN disabled_users d ON d.user_id=users.id
                   WHERE token_hash = ? AND expires > ? AND d.user_id IS NULL""", (token_hash(token), int(time.time())),
            ).fetchone()
            return dict(row) if row else None

    def logout(self, token):
        with self.connection() as db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))

    def users(self, query="", page=1, size=20):
        with self.connection() as db:
            filters = "WHERE instr(u.username, ?) > 0 OR instr(p.display_name, ?) > 0"
            args = (query, query)
            base = "FROM users u LEFT JOIN profiles p ON p.user_id=u.id LEFT JOIN disabled_users d ON d.user_id=u.id"
            count = db.execute(f"SELECT COUNT(*) AS total {base} {filters}", args).fetchone()["total"]
            rows = db.execute(f"""SELECT u.id, u.username, u.role, p.display_name,
                                 CASE WHEN d.user_id IS NULL THEN 1 ELSE 0 END AS enabled
                                 {base} {filters} ORDER BY u.id LIMIT ? OFFSET ?""",
                              (*args, size, (page-1)*size))
            return [dict(row, enabled=bool(row["enabled"])) for row in rows], count

    def create_user(self, user):
        # Ordinary members only; never expose password hashes or promote roles via this endpoint.
        hashed = password_hash(user["password"])
        try:
            with self.connection() as db:
                user_id = db.execute("INSERT INTO users(username,password_hash,role) VALUES (?,?,'member')",
                                     (user["username"], hashed)).lastrowid
                db.execute("INSERT INTO profiles VALUES (?, ?, 26, 'female', 165, 61, 'light', 'maintain', '清淡')",
                           (user_id, user["display_name"]))
                return user_id
        except self.integrity_error as exc:
            raise Invalid("账号已存在。") from exc

    def _managed_user(self, db, actor_id, user_id):
        # Serialize changes to both accounts, including two admins attempting
        # to disable or demote each other at the same time.
        db.execute("UPDATE users SET role=role WHERE id IN (?, ?)", (actor_id, user_id))
        actor = db.execute("""SELECT u.id FROM users u LEFT JOIN disabled_users d ON d.user_id=u.id
                              WHERE u.id=? AND u.role='user_admin' AND d.user_id IS NULL""",
                           (actor_id,)).fetchone()
        if not actor:
            raise Invalid("当前账号的权限已变更，请重新登录。")
        return db.execute("SELECT role FROM users WHERE id=?", (user_id,)).fetchone()

    def set_user_role(self, actor_id, user_id, role):
        if actor_id == user_id:
            raise Invalid("不能修改自己的角色。")
        with self.connection() as db:
            row = self._managed_user(db, actor_id, user_id)
            if not row:
                return False
            if row["role"] == role:
                raise Invalid("请选择与当前角色不同的新角色。")
            db.execute("UPDATE users SET role=? WHERE id=?", (role, user_id))
            db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            return True

    def set_user_enabled(self, actor_id, user_id, enabled):
        if actor_id == user_id and not enabled:
            raise Invalid("不能停用自己的账号。")
        with self.connection() as db:
            if not self._managed_user(db, actor_id, user_id):
                return False
            db.execute("DELETE FROM disabled_users WHERE user_id=?", (user_id,))
            if not enabled:
                db.execute("INSERT INTO disabled_users VALUES (?)", (user_id,))
                db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            return True

    def reset_user_password(self, actor_id, user_id, password):
        hashed = password_hash(password)
        with self.connection() as db:
            if not self._managed_user(db, actor_id, user_id):
                return False
            db.execute("UPDATE users SET password_hash=? WHERE id=?", (hashed, user_id))
            db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            return True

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

    def validate_recipe(self, dish):
        ids = [i["id"] for i in dish["ingredients"]]
        self.validate_ingredients(ids)
        if len(set(ids)) != len(ids):
            raise Invalid("同一道菜不能重复选择食材，请合并用量。")
        if sum(i["grams"] for i in dish["ingredients"]) > 1500:
            raise Invalid("一道菜的单份总重量不能超过 1500 克。")

    def create_dish(self, dish):
        self.validate_recipe(dish)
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

    def update_dish(self, dish_id, dish):
        self.validate_recipe(dish)
        try:
            with self.connection() as db:
                if not db.execute("SELECT id FROM dishes WHERE id=?", (dish_id,)).fetchone():
                    return False
                db.execute("""UPDATE dishes SET name=?, meal=?, flavor=?, description=? WHERE id=?""",
                    (dish["name"], dish["meal"], dish["flavor"], dish["description"], dish_id))
                db.execute("DELETE FROM dish_ingredients WHERE dish_id=?", (dish_id,))
                db.executemany("INSERT INTO dish_ingredients VALUES (?, ?, ?)", [
                    (dish_id, i["id"], i["grams"]) for i in dish["ingredients"]
                ])
                return True
        except self.integrity_error as exc:
            raise Invalid("菜品名称已存在。") from exc

    def set_image(self, dish_id, key):
        with self.connection() as db:
            return bool(db.execute("UPDATE dishes SET image_key=? WHERE id=?", (key, dish_id)).rowcount)

    @staticmethod
    def _record_table(source):
        if source not in {"catalog", "manual"}:
            raise Invalid("无效的就餐记录来源。")
        return "intake_records" if source == "catalog" else "manual_intake_records"

    def _lock_record_owner(self, db, user_id):
        # Serialize changes for one user so a "whole meal not eaten" marker
        # cannot race with a food entry. Also starts SQLite's write transaction.
        db.execute("UPDATE users SET username=username WHERE id=?", (user_id,))

    def _meal_state(self, db, user_id, eaten_on, meal, *, skipped=False, ignore=None):
        catalog_id = ignore[1] if ignore and ignore[0] == "catalog" else 0
        manual_id = ignore[1] if ignore and ignore[0] == "manual" else 0
        if skipped:
            other_food = db.execute(
                "SELECT id FROM intake_records WHERE user_id=? AND eaten_on=? AND meal=? AND id<>? LIMIT 1",
                (user_id, eaten_on, meal, catalog_id)).fetchone()
            other_manual = db.execute(
                "SELECT id FROM manual_intake_records WHERE user_id=? AND eaten_on=? AND meal=? AND id<>? LIMIT 1",
                (user_id, eaten_on, meal, manual_id)).fetchone()
            if other_food or other_manual:
                raise Invalid("该日该餐还有其他实际记录。请先修改或删除其他记录，再标记整餐未进食。")
        elif db.execute(
            """SELECT id FROM manual_intake_records WHERE user_id=? AND eaten_on=? AND meal=?
               AND record_kind='skipped' AND id<>? LIMIT 1""",
            (user_id, eaten_on, meal, manual_id)).fetchone():
            raise Invalid("该日该餐已标记未进食，请先修改或删除该标记，再记录食物。")

    def records(self, user_id, page, size, eaten_on=None):
        date_filter = " AND eaten_on=?" if eaten_on is not None else ""
        params = (user_id, eaten_on) if eaten_on is not None else (user_id,)
        with self.connection() as db:
            count = sum(db.execute(f"SELECT count(*) AS total FROM {table} WHERE user_id=?{date_filter}", params).fetchone()["total"]
                        for table in ("intake_records", "manual_intake_records"))
            rows = db.execute(
                f"""SELECT * FROM (
                   SELECT r.id, r.dish_id, r.dish_name, r.eaten_on, r.meal, r.portions,
                          COALESCE(w.grams, n.grams * r.portions) AS grams, r.kcal, r.protein, r.carbs, r.fat,
                          'catalog' AS record_source, 'catalog' AS record_kind, NULL AS amount_note, a.quantity,
                          NULL AS estimate_metadata, r.photo IS NOT NULL AS has_photo
                   FROM intake_records r JOIN dish_nutrition n ON n.dish_id=r.dish_id
                   LEFT JOIN intake_record_weights w ON w.record_id=r.id
                   LEFT JOIN catalog_intake_amounts a ON a.record_id=r.id
                   WHERE r.user_id=?{" AND r.eaten_on=?" if eaten_on is not None else ""}
                   UNION ALL
                   SELECT m.id, NULL, m.dish_name, m.eaten_on, m.meal, NULL, m.grams, m.kcal, m.protein, m.carbs, m.fat,
                          'manual', m.record_kind, m.amount_note, NULL, e.metadata, m.photo IS NOT NULL
                   FROM manual_intake_records m LEFT JOIN manual_intake_estimates e ON e.record_id=m.id WHERE m.user_id=?{" AND m.eaten_on=?" if eaten_on is not None else ""}
                   ) AS actual_records ORDER BY eaten_on DESC, id DESC, record_source LIMIT ? OFFSET ?""",
                (*params, *params, size, (page - 1) * size),
            )
            result = []
            for row in rows:
                item = dict(row)
                meta = item.pop("estimate_metadata")
                item["has_photo"] = bool(item["has_photo"])
                item["estimate"] = json.loads(meta) if meta else None
                if item["quantity"] in QUANTITIES:
                    item["amount_note"] = QUANTITIES[item["quantity"]][1]
                result.append(item)
            return result, count

    def _insert_catalog_record(self, db, user_id, dish_id, name, eaten_on, meal, portions, grams, values, record_id=None, quantity=None):
        if record_id is None:
            cursor = db.execute("""INSERT INTO intake_records(user_id,dish_id,dish_name,eaten_on,meal,portions,kcal,protein,carbs,fat)
                                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (user_id, dish_id, name, eaten_on, meal, portions, *values))
            record_id = cursor.lastrowid
        else:
            db.execute("""INSERT INTO intake_records(id,user_id,dish_id,dish_name,eaten_on,meal,portions,kcal,protein,carbs,fat)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (record_id, user_id, dish_id, name, eaten_on, meal, portions, *values))
        db.execute("INSERT INTO intake_record_weights VALUES (?, ?)", (record_id, grams))
        if quantity:
            db.execute("INSERT INTO catalog_intake_amounts VALUES (?, ?)", (record_id, quantity))
        return record_id

    def log_meal(self, user_id, record):
        if record["eaten_on"] > date.today():
            raise Invalid("不能记录未来的就餐日期。")
        eaten_on = record["eaten_on"].isoformat()
        quantity = record.get("quantity")
        portions = QUANTITIES[quantity][0] if quantity else record["portions"]
        with self.connection() as db:
            self._lock_record_owner(db, user_id)
            self._meal_state(db, user_id, eaten_on, record["meal"])
            if record.get("plan_id"):
                row = db.execute("SELECT snapshot FROM plans WHERE id=? AND user_id=?",
                                 (record["plan_id"], user_id)).fetchone()
                if not row:
                    raise Invalid("规划方案不存在或已删除。")
                plan = json.loads(row["snapshot"])
                dish = next((m for m in plan["meals"] if m["meal"] == record.get("plan_meal")
                             and m["dish_id"] == record["dish_id"]), None)
                if dish is None:
                    raise Invalid("规划菜品与原方案不一致。")
                scale = portions / dish["portions"]
                values = [dish["nutrients"][n] * scale for n in NUTRIENTS]
                grams = dish["grams"] * scale
                name = dish["name"]
            else:
                dish = db.execute("""SELECT d.name, n.* FROM dishes d JOIN dish_nutrition n ON d.id=n.dish_id
                                     WHERE d.id=?""", (record["dish_id"],)).fetchone()
                if not dish:
                    raise Invalid("菜品不存在。")
                values = [dish[n] * portions for n in NUTRIENTS]
                grams = dish["grams"] * portions
                name = dish["name"]
            record_id = self._insert_catalog_record(db, user_id, record["dish_id"], name, eaten_on,
                                                    record["meal"], portions, grams, values, quantity=quantity)
            self._attach_photo(db, user_id, record_id, "catalog", record.get("_photo"))
            return record_id

    def _attach_photo(self, db, user_id, record_id, source, photo):
        if photo:
            table = self._record_table(source)
            db.execute(f"UPDATE {table} SET photo=? WHERE id=? AND user_id=?", (photo, record_id, user_id))

    def record_photo(self, user_id, record_id, source):
        table = self._record_table(source)
        with self.connection() as db:
            row = db.execute(f"SELECT photo FROM {table} WHERE id=? AND user_id=?", (record_id, user_id)).fetchone()
            return row["photo"] if row else None

    def save_actual_record(self, user_id, record, old_source=None, old_id=None):
        """Create/edit actual intake; moving sources is one atomic transaction."""
        if record["eaten_on"] > date.today():
            raise Invalid("不能记录未来的就餐日期。")
        eaten_on, meal, kind = record["eaten_on"].isoformat(), record["meal"], record["kind"]
        source = "catalog" if kind == "catalog" else "manual"
        with self.connection() as db:
            self._lock_record_owner(db, user_id)
            previous = None
            if old_id is not None:
                table = self._record_table(old_source)
                if old_source == "catalog":
                    previous = db.execute(
                        """SELECT r.*, COALESCE(w.grams, n.grams*r.portions) AS grams
                           FROM intake_records r LEFT JOIN intake_record_weights w ON w.record_id=r.id
                           JOIN dish_nutrition n ON n.dish_id=r.dish_id WHERE r.id=? AND r.user_id=?""",
                        (old_id, user_id)).fetchone()
                else:
                    previous = db.execute("""SELECT m.*, e.metadata AS estimate_metadata FROM manual_intake_records m
                                          LEFT JOIN manual_intake_estimates e ON e.record_id=m.id WHERE m.id=? AND m.user_id=?""",
                                          (old_id, user_id)).fetchone()
                if previous is None:
                    return None
            self._meal_state(db, user_id, eaten_on, meal, skipped=kind == "skipped",
                             ignore=(old_source, old_id) if previous is not None else None)
            estimate = record.get("_estimate")
            if kind == "catalog":
                grams = record["grams"]
                quantity = record.get("quantity")
                # When only quantity changes, use the stored nutritional snapshot,
                # not a recipe that an administrator may have modified since.
                if previous is not None and old_source == "catalog" and previous["dish_id"] == record["dish_id"]:
                    if quantity:
                        grams = previous["grams"] / previous["portions"] * QUANTITIES[quantity][0]
                    ratio = grams / previous["grams"]
                    portions = previous["portions"] * ratio
                    values = [previous[n] * ratio for n in NUTRIENTS]
                    name = previous["dish_name"]
                else:
                    dish = db.execute("""SELECT d.name, n.* FROM dishes d JOIN dish_nutrition n ON d.id=n.dish_id
                                         WHERE d.id=?""", (record["dish_id"],)).fetchone()
                    if not dish:
                        raise Invalid("菜品不存在。")
                    if quantity:
                        grams = dish["grams"] * QUANTITIES[quantity][0]
                    portions = grams / dish["grams"]
                    values = [dish[n] * portions for n in NUTRIENTS]
                    name = dish["name"]
            else:
                grams = 0 if kind == "skipped" else record["grams"]
                name = "未进食" if kind == "skipped" else record["name"]
                values = [0 if kind == "skipped" else record[n] for n in NUTRIENTS]
                # Preserve provenance if an edit keeps an existing estimate.
                # Edited fields become user input; newly estimated fields are marked.
                if (kind == "custom" and previous is not None and old_source == "manual"
                        and previous["estimate_metadata"] and previous["dish_name"] == name
                        and previous["amount_note"] == record["amount_note"]):
                    old_meta = json.loads(previous["estimate_metadata"])
                    unchanged = [k for k in old_meta["fields"] if record[k] == previous[k]]
                    if unchanged:
                        if estimate:
                            estimate["fields"] = list(dict.fromkeys(unchanged + estimate["fields"]))
                            if old_meta["source"] != estimate["source"]:
                                estimate["source"] = "混合参考"
                        else:
                            estimate = dict(old_meta, fields=unchanged)
            # Replace catalog entries through existing delete+insert triggers so
            # daily aggregates are corrected even when the date/meal changes.
            # Same-source corrections preserve the ID; cross-source corrections
            # use a fresh ID and the owning source returned to the caller.
            reuse = old_id if previous is not None and old_source == source else None
            if previous is not None:
                db.execute(f"DELETE FROM {self._record_table(old_source)} WHERE id=? AND user_id=?", (old_id, user_id))
            if kind == "catalog":
                record_id = self._insert_catalog_record(db, user_id, record["dish_id"], name, eaten_on,
                                                       meal, portions, grams, values, reuse, quantity=quantity)
            else:
                fields = (user_id, kind, name, eaten_on, meal, grams, record["amount_note"], *values)
                if reuse is None:
                    record_id = db.execute(
                        """INSERT INTO manual_intake_records(user_id,record_kind,dish_name,eaten_on,meal,grams,amount_note,kcal,protein,carbs,fat)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", fields).lastrowid
                else:
                    db.execute(
                        """INSERT INTO manual_intake_records(id,user_id,record_kind,dish_name,eaten_on,meal,grams,amount_note,kcal,protein,carbs,fat)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (reuse, *fields))
                    record_id = reuse
                if estimate and kind == "custom":
                    db.execute("INSERT INTO manual_intake_estimates VALUES (?, ?)",
                               (record_id, json.dumps(estimate, ensure_ascii=False)))
            if kind != "skipped":
                photo = record.get("_photo", previous["photo"] if previous is not None else None)
                self._attach_photo(db, user_id, record_id, source, photo)
            return {"id": record_id, "record_source": source, "record_kind": kind, "estimate": estimate}

    def owns_record(self, user_id, record_id, source="catalog"):
        table = self._record_table(source)
        with self.connection() as db:
            return db.execute(f"SELECT id FROM {table} WHERE user_id=? AND id=?", (user_id, record_id)).fetchone() is not None

    def delete_record(self, user_id, record_id, source="catalog"):
        table = self._record_table(source)
        with self.connection() as db:
            self._lock_record_owner(db, user_id)
            return bool(db.execute(f"DELETE FROM {table} WHERE user_id=? AND id=?", (user_id, record_id)).rowcount)

    def recent_dishes(self, user_id, start, end):
        with self.connection() as db:
            return {row["dish_id"]: row["total"] for row in db.execute(
                """SELECT dish_id, COUNT(*) AS total FROM intake_records WHERE user_id=? AND eaten_on BETWEEN ? AND ?
                   GROUP BY dish_id""", (user_id, start, end),
            ).fetchall()}

    def intake_patterns(self, user_id, start, end):
        """Read light-weight taste evidence for actual entries only."""
        with self.connection() as db:
            return [dict(row) for row in db.execute(
                """SELECT r.eaten_on, r.meal, r.dish_name,
                          CASE WHEN d.name=r.dish_name THEN d.flavor ELSE NULL END AS flavor
                   FROM intake_records r LEFT JOIN dishes d ON d.id=r.dish_id
                   WHERE r.user_id=? AND r.eaten_on BETWEEN ? AND ?
                   UNION ALL
                   SELECT m.eaten_on, m.meal, m.dish_name, NULL AS flavor
                   FROM manual_intake_records m
                   WHERE m.user_id=? AND m.eaten_on BETWEEN ? AND ? AND m.record_kind='custom'""",
                (user_id, start, end, user_id, start, end),
            ).fetchall()]

    def daily_meals(self, user_id, start, end):
        with self.connection() as db:
            # One read snapshot across both record types. The catalog side is
            # maintained by existing triggers; manual rows are grouped here.
            rows = db.execute(
                """SELECT eaten_on, meal, entries, kcal, protein, carbs, fat, 'catalog' AS record_kind, 0 AS estimated
                   FROM intake_daily_meals WHERE user_id=? AND eaten_on BETWEEN ? AND ?
                   UNION ALL
                   SELECT m.eaten_on, m.meal, 1, m.kcal, m.protein, m.carbs, m.fat, m.record_kind,
                          CASE WHEN e.record_id IS NULL THEN 0 ELSE 1 END
                   FROM manual_intake_records m LEFT JOIN manual_intake_estimates e ON e.record_id=m.id
                   WHERE m.user_id=? AND m.eaten_on BETWEEN ? AND ?""",
                (user_id, start, end, user_id, start, end),
            )
            index = {}
            for item in rows:
                key = (item["eaten_on"], item["meal"])
                row = index.setdefault(key, {"eaten_on": key[0], "meal": key[1], "entries": 0,
                    **{n: 0 for n in NUTRIENTS}, "unknown": {n: 0 for n in NUTRIENTS}, "skipped": False})
                row["entries"] += item["entries"]
                row["estimated"] = row.get("estimated", 0) + item["estimated"]
                row["skipped"] = row["skipped"] or item["record_kind"] == "skipped"
                for n in NUTRIENTS:
                    if item[n] is None:
                        row["unknown"][n] += 1
                    else:
                        row[n] += item[n]
            return list(index.values())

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

    def delete_plan(self, user_id, plan_id):
        with self.connection() as db:
            changed = db.execute("DELETE FROM plans WHERE id=? AND user_id=?", (plan_id, user_id))
            if not changed.rowcount:
                return False
            db.execute("INSERT INTO document_deletions VALUES (?, ?)", (plan_id, user_id))
            return True

    def pending_deletions(self, limit=20):
        with self.connection() as db:
            return [dict(r) for r in db.execute("SELECT * FROM document_deletions ORDER BY plan_id LIMIT ?", (limit,))]

    def mark_deleted(self, plan_id):
        with self.connection() as db:
            db.execute("DELETE FROM document_deletions WHERE plan_id=?", (plan_id,))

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
            return (db.execute("SELECT COUNT(*) AS total FROM document_outbox WHERE delivered=0").fetchone()["total"]
                    + db.execute("SELECT COUNT(*) AS total FROM document_deletions").fetchone()["total"])

    def ping(self):
        with self.connection() as db:
            db.execute("SELECT 1").fetchone()
