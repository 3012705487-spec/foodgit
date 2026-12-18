"""Check the chosen recipes and quantities against the compiled request before saving."""
from .nutrition import LABELS
from .planner import DIET_EXCLUSIONS, MEAL_NAMES, matches_group, meets_energy_preference
from .storage import NUTRIENTS, Invalid


def review_plan(plan, intent, catalog):
    chosen = plan["meals"]
    skipped = plan.get("skipped_meals", [])
    expected_skips = [m for m in MEAL_NAMES if intent.get("meals", {}).get(m, {}).get("skip_meal")]
    if (skipped != expected_skips or sorted(meal["meal"] for meal in chosen)
            != sorted(set(MEAL_NAMES) - set(expected_skips))):
        raise Invalid("方案复核失败，餐次结果与明确的不安排要求不一致。请重新生成。")
    recipes = {dish["id"]: dish for dish in catalog}
    chosen_dishes = {meal["meal"]: meal for meal in chosen}
    rows = []

    def add(scope, rule, passed, *, required=False, actual=None):
        entry = {"scope": scope, "rule": rule, "status": "met" if passed else "unmet", "required": required}
        if actual is not None:
            entry["actual"] = actual
        rows.append(entry)

    actual_meals = {}
    for meal in chosen:
        recipe = recipes.get(meal["dish_id"])
        if recipe is None or recipe["meal"] != meal.get("catalog_meal", meal["meal"]):
            raise Invalid("方案复核失败，候选菜品与餐次不一致。请重新生成。")
        if recipe["meal"] != meal["meal"]:
            if meal["meal"] not in plan["search"].get("alternate_meals", []):
                raise Invalid("方案复核失败，餐次替代未经规划器确认。请重新生成。")
            recipe = dict(recipe, meal=meal["meal"])
        ingredient_ids = {item["id"] for item in recipe["ingredients"]}
        actual_amounts = {key: round(recipe[key] * meal["portions"] * 10) / 10 for key in NUTRIENTS}
        actual_weights = {item["id"]: round(item["grams"] * meal["portions"], 1) for item in recipe["ingredients"]}
        if (actual_weights != {item["id"]: item["grams"] for item in meal["ingredients"]}
                or actual_amounts != meal["nutrients"]
                or round(recipe["grams"] * meal["portions"], 1) != meal["grams"]
                or recipe["grams"] != meal["standard_grams"]):
            raise Invalid("方案复核失败，菜品或营养数据不一致。请重新生成。")
        actual_meals[meal["meal"]] = (recipe, ingredient_ids, actual_amounts)
    day_totals = {key: round(sum(item[2][key] for item in actual_meals.values()), 1) for key in NUTRIENTS}
    if day_totals != plan["totals"]:
        raise Invalid("方案复核失败，全天营养汇总不一致。请重新生成。")

    def check(scope, prefs, selected, amounts, requested_flavor):
        excluded_ids = set(prefs.get("excluded_ids", ()))
        excluded_dishes = set(prefs.get("excluded_dish_ids", ()))
        if excluded_ids or excluded_dishes:
            safe = all(dish["id"] not in excluded_dishes and not (ids & excluded_ids)
                       for dish, ids, _ in selected)
            names = prefs.get("excluded_names", []) + prefs.get("excluded_dishes", [])
            add(scope, "排除 " + "、".join(names), safe, required=True)
        if categories := DIET_EXCLUSIONS.get(prefs.get("diet")):
            safe = all(item["category"] not in categories for dish, _, _ in selected for item in dish["ingredients"])
            add(scope, "全素" if prefs["diet"] == "vegan" else "蛋奶素", safe, required=True)
        if prefs.get("no_spicy"):
            add(scope, "不吃辣", all(dish["flavor"] != "微辣" for dish, _, _ in selected), required=True)
        for key, required, prefix in (("require", True, "必须包含 "), ("prefer", False, "优先安排 "), ("avoid", False, "尽量少选 ")):
            for group in prefs.get(key, []):
                matched = [MEAL_NAMES[dish["meal"]] for dish, ids, _ in selected
                           if matches_group(group, dish["id"], ids)]
                label = prefix + group["name"]
                if scope == "全天" and key in {"require", "prefer"}:
                    label += "（至少一餐）"
                add(scope, label, not matched if key == "avoid" else bool(matched), required=required,
                    actual=("命中：" + "、".join(matched) if matched else "未命中任何适用餐次"))
        for group in prefs.get("semantic_preferences", []):
            relevant = [dish for dish, _, _ in selected if dish["meal"] in group["candidate_meals"]]
            if not relevant:
                continue
            matched = [dish["name"] for dish in relevant if dish["id"] in group["dish_ids"]]
            actual = f"{len(matched)}/{len(relevant)} 餐命中语义候选"
            if matched:
                actual += "：" + "、".join(matched)
            add(scope, "语义候选 · " + group["label"], len(matched) == len(relevant), actual=actual)
        for field, required in (("nutrients", True), ("nutrient_targets", False)):
            for key, bounds in prefs.get(field, {}).items():
                lo, hi = bounds["min"], bounds["max"]
                label, unit = LABELS[key]
                parts = ([f"至少 {lo:g}"] if lo is not None else []) + ([f"最多 {hi:g}"] if hi is not None else [])
                actual = amounts[key]
                passed = (lo is None or actual >= lo) and (hi is None or actual <= hi)
                prefix = "" if required else "参考目标 "
                add(scope, f"{prefix}{label}{'、'.join(parts)} {unit}", passed, required=required, actual=f"{actual:g} {unit}")
        if requested_flavor:
            actual = "、".join(dish["flavor"] for dish, _, _ in selected)
            add(scope, f"口味偏好 {requested_flavor}",
                all(dish["flavor"] == requested_flavor for dish, _, _ in selected), actual=actual)
        if prefs.get("soft_texture"):
            flags = [chosen_dishes[dish["meal"]]["soft_texture"] for dish, _, _ in selected]
            add(scope, "优先软口感", all(flags))

        for flag, label, nutrient in (("high_protein", "高蛋白偏好", "protein"), ("low_carb", "少碳水偏好", "carbs"),
                                       ("low_fat", "低脂偏好", "fat")):
            if prefs.get(flag):
                rows.append({"scope": scope, "rule": label, "status": "ranked", "required": False,
                             "actual": f"{LABELS[nutrient][0]} {amounts[nutrient]:g} g"})
        if prefs.get("light_oil"):
            oil = sum(item["grams"] * chosen_dishes[dish["meal"]]["portions"]
                      for dish, _, _ in selected for item in dish["ingredients"] if item["category"] == "oil")
            rows.append({"scope": scope, "rule": "少添加油偏好", "status": "ranked", "required": False,
                         "actual": f"配方添加油 {oil:g} g"})
        if prefs.get("more_variety"):
            repeated = sum(chosen_dishes[dish["meal"]]["recent_count"] for dish, _, _ in selected)
            rows.append({"scope": scope, "rule": "尽量少重复近期菜品", "status": "ranked", "required": False,
                         "actual": f"入选菜品近 7 天共记录 {repeated} 次"})

    all_selected = list(actual_meals.values())
    day_flavor = intent.get("requested_flavor")
    check("全天", intent, all_selected, day_totals, None)
    for meal, selected in actual_meals.items():
        prefs = intent["meals"].get(meal, {})
        scope = MEAL_NAMES[meal]
        check(scope, prefs, [selected], selected[2], prefs.get("flavor") or day_flavor)
        if size := plan["size_preferences"].get(meal):
            actual = selected[2]["kcal"]
            kind = prefs["portion_size"]
            target = size["target_kcal"]
            add(scope, f"{'少吃一点' if kind == 'smaller' else '多吃一点'}（约 {target:g} kcal）",
                meets_energy_preference(kind, actual, target), actual=f"{actual:g} kcal")

    for meal in skipped:
        add(MEAL_NAMES[meal], "本餐不安排", meal not in actual_meals, required=True, actual="未规划菜品")
        # An explicit numeric max of zero can be validated against no planned
        # intake; do not claim taste, texture or food preferences were met.
        prefs = intent["meals"].get(meal, {})
        for key, bounds in prefs.get("nutrients", {}).items():
            lo, hi = bounds["min"], bounds["max"]
            label, unit = LABELS[key]
            add(MEAL_NAMES[meal], f"{label}限制", (lo is None or lo <= 0) and (hi is None or hi >= 0),
                required=True, actual=f"未安排（0 {unit} 计划量）")
        for group in prefs.get("prefer", []):
            add(MEAL_NAMES[meal], "优先安排 " + group["name"], False, actual="本餐未安排")
    if failed := [f"{row['scope']} {row['rule']}" for row in rows if row["required"] and row["status"] != "met"]:
        raise Invalid("方案未通过硬性条件复核：" + "、".join(failed) + "。请重新生成。")
    return rows
