"""Approximate actual food amounts. No diagnosis or diet recommendations.

Catalog units refer to one standard recipe, not a universal bowl size.
Manual estimates use edible-food data and transparent typical portion assumptions.
"""
import math
import re
from dataclasses import dataclass

COUNTS = {"half": (0.5, "半"), "one": (1, "一"), "two": (2, "两"),
          "three": (3, "三"), "four": (4, "四"), "five": (5, "五")}
UNITS = ("份", "碗", "盘", "个", "杯", "块")
QUANTITIES = {f"{count}:{unit}": (factor, label + unit)
              for count, (factor, label) in COUNTS.items() for unit in UNITS}
FIELDS = ("grams", "kcal", "protein", "carbs", "fat")
NUMBER = {"半": .5, "一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5,
          "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
AMOUNT_RE = r"(?P<num>半|[一两二三四五六七八九十]|\d+(?:\.\d+)?)\s*(?P<unit>克|g|毫升|ml|碗|盘|份|个|杯|块|片|根|瓶|盒|勺)"
PREFIX = re.compile(r"^" + AMOUNT_RE + r"\s*", re.I)
SUFFIX = re.compile(r"\s*" + AMOUNT_RE + r"$", re.I)
FULL = re.compile(r"^" + AMOUNT_RE + r"$", re.I)

# Typical ready-to-eat values, not measured nutrition labels. Prefer actual local
# recipe/ingredient data when exactly matched. Values are grams per 100g.
# Each entry: (protein, carbs, fat, typical serving grams, single-item grams).
COMMON = {
    "米饭": (2.6, 28, .3, 150, 150),
    "白米饭": (2.6, 28, .3, 150, 150),
    "白粥": (1.2, 10, .2, 250, 250),
    "小米粥": (1.5, 11, .5, 250, 250),
    "番茄炒蛋": (6, 4, 7.5, 180, 180),
    "西红柿炒鸡蛋": (6, 4, 7.5, 180, 180),
    "番茄鸡蛋": (6, 4, 7.5, 180, 180),
    "水煮蛋": (13, 1, 10, 50, 50),
    "煮鸡蛋": (13, 1, 10, 50, 50),
    "煎蛋": (13, 1, 15, 55, 55),
    "馒头": (7, 47, 1, 80, 80),
    "包子": (8, 32, 6, 100, 100),
    "面包": (9, 49, 6, 60, 60),
    "吐司": (9, 49, 5, 60, 30),
    "牛奶": (3.3, 4.8, 3.5, 250, 250),
    "酸奶": (3.4, 10, 3, 150, 150),
    "豆浆": (3, 3, 1.7, 250, 250),
    "面条": (4.5, 25, 1, 250, 250),
    "牛肉面": (6, 19, 4, 400, 400),
    "蛋炒饭": (5, 25, 7, 250, 250),
    "饺子": (8, 25, 7, 180, 25),
    "水饺": (8, 25, 7, 180, 25),
    "汉堡": (11, 23, 12, 180, 180),
    "薯条": (3.5, 39, 15, 100, 10),
    "橙子": (.9, 12, .2, 150, 150),
    "鸡蛋羹": (6, 1, 5, 180, 180),
    "清水": (0, 0, 0, 250, 250),
    "水": (0, 0, 0, 250, 250),
}
SINGLE = {"鸡蛋": 50, "苹果": 150, "香蕉": 110, "梨": 150, "芒果": 150,
          "红薯": 150, "全麦面包": 30, "土豆": 150}
ALIASES = {"西红柿": "番茄", "大米饭": "大米饭", "鸡胸": "鸡胸肉"}

@dataclass
class Food:
    grams: float
    protein: float
    carbs: float
    fat: float
    single: float
    serving: float
    basis: str

def lookup_food(name, dishes, ingredients):
    for dish in dishes:
        if dish["name"] == name:
            g = dish["grams"]
            if g > 0:
                return Food(g, *(dish[k] / g * 100 for k in ("protein", "carbs", "fat")), g, g, "菜库配方")
    if name in COMMON:
        p, c, f, serving, single = COMMON[name]
        return Food(serving, p, c, f, single, serving, "常见熟食参考")
    name = ALIASES.get(name, name)
    for ing in ingredients:
        if ing["name"] == name:
            cat = ing["category"]
            serving = SINGLE.get(name, {"grain": 150, "fruit": 150, "dairy": 200, "soy": 150,
                                      "egg": 50, "meat": 100, "seafood": 100,
                                      "vegetable": 150, "legume": 100, "oil": 10}.get(cat, 30))
            return Food(serving, ing["protein_100g"], ing["carbs_100g"], ing["fat_100g"],
                        SINGLE.get(name, serving), serving, "食材库")
    return None

def amount_value(match, food):
    number = match.group("num")
    count = NUMBER[number] if number in NUMBER else float(number)
    unit = match.group("unit").lower()
    if not 0 < count <= 10000:
        return None
    if unit in ("克", "g"):
        return count
    if unit in ("毫升", "ml"):
        return count  # only used for clearly identifiable drinks
    if unit in ("个", "块", "片", "根"):
        return count * food.single
    if unit in ("杯", "瓶", "盒"):
        return count * food.serving
    if unit == "勺":
        return count * 10
    return count * food.serving

def local_estimate(name, amount, grams, dishes, ingredients):
    # A full exact dish name wins over splitting; otherwise handle separately
    # named foods, never silently ignore an unrecognized component.
    name = re.sub(r"^(?:我)?(?:吃了|喝了|吃的是|喝的是)\s*", "", name.strip())
    parts = [name] if lookup_food(name, dishes, ingredients) else re.split(r"[、，,；;\n+]|(?:以及|和)", name)
    parts = [p.strip() for p in parts if p.strip()]
    if not parts or len(parts) > 12:
        return None
    note = FULL.fullmatch((amount or "").strip())
    if amount and not note and not (grams is not None and len(parts) == 1):
        return None
    if note and len(parts) > 1:
        return None  # global serving note doesn't specify proportions
    totals = dict.fromkeys(("grams", "protein", "carbs", "fat"), 0.0)
    basis = []
    for part in parts:
        match = PREFIX.match(part)
        if match:
            food_name = part[match.end():].strip()
        else:
            match = SUFFIX.search(part)
            food_name = part[:match.start()].strip() if match else part
        food = lookup_food(food_name, dishes, ingredients)
        if food is None:
            return None
        match = note or match
        if match and match.group("unit").lower() in ("毫升", "ml") and food_name not in ("牛奶", "豆浆", "水", "清水", "低脂牛奶", "无糖豆浆"):
            return None
        weight = amount_value(match, food) if match else food.serving
        if weight is None or weight <= 0:
            return None
        totals["grams"] += weight
        for key in ("protein", "carbs", "fat"):
            totals[key] += getattr(food, key) * weight / 100
        basis.append(f"{food_name}约{round(weight)}g（{food.basis}）")
    if grams is not None:
        ratio = grams / totals["grams"]
        for key in ("protein", "carbs", "fat"):
            totals[key] *= ratio
        totals["grams"] = grams
    totals["kcal"] = 4 * (totals["protein"] + totals["carbs"]) + 9 * totals["fat"]
    if not valid_estimate(totals):
        return None
    return totals, "本地参考", "、".join(basis) if grams is None else "按用户填写的总重量及参考食物配比估算"

def valid_estimate(data):
    try:
        if any(type(data.get(k)) not in (int, float) or not math.isfinite(data[k]) for k in FIELDS):
            return False
        g = data["grams"]
        return (0 < g <= 10000 and all(0 <= data[k] <= g for k in ("protein", "carbs", "fat"))
                and sum(data[k] for k in ("protein", "carbs", "fat")) <= g * 1.01
                and 0 <= data["kcal"] <= g * 9.1
                and abs(data["kcal"] - (4*(data["protein"]+data["carbs"])+9*data["fat"])) <= max(10, data["kcal"]*.1))
    except (KeyError, TypeError, ValueError):
        return False

def estimate_record(record, store, client=None):
    """Fill only missing fields; return metadata for persisted provenance."""
    if record["kind"] != "custom" or not record.get("estimate_missing") or all(record[k] is not None for k in FIELDS):
        return record
    result = local_estimate(record["name"], record["amount_note"], record["grams"], store.dishes()[0], store.ingredients())
    if (result is None and client is not None and hasattr(client, "estimate_intake")
            and record["name"].strip() not in {"食物", "餐食", "饭菜", "一餐", "不知道", "随便", "吃了东西", "实际吃了东西"}):
        raw = client.estimate_intake({k: record[k] for k in ("name", "amount_note", "grams")})
        if isinstance(raw, dict) and set(raw) == {"grams", "protein", "carbs", "fat"}:
            try:
                if any(type(raw[k]) not in (int,float) or not math.isfinite(raw[k]) for k in raw):
                    raise ValueError("invalid estimate")
                raw["kcal"] = 4*(raw["protein"]+raw["carbs"])+9*raw["fat"]
                if valid_estimate(raw) and (raw["grams"] <= 3000 or record["grams"] is not None):
                    if record["grams"] is not None:
                        ratio = record["grams"]/raw["grams"]
                        raw = {k: v*ratio for k,v in raw.items()}
                    if valid_estimate(raw):
                        result = raw, "DeepSeek参考", "按常见食物配方、份量和已填写信息粗略估算"
            except (ValueError, TypeError, KeyError, OverflowError):
                pass
    if result is None:
        return record
    values, source, basis = result
    filled = [k for k in FIELDS if record[k] is None]
    record = dict(record)
    for k in filled:
        record[k] = round(values[k], 1)
        if k == "grams":
            record[k] = max(.1, record[k])
    record["_estimate"] = {"fields": filled, "source": source, "basis": basis[:500]}
    return record
