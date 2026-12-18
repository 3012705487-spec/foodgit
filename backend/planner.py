"""Select three catalog dishes and portions under the validated meal constraints."""
from dataclasses import dataclass
from math import ceil, floor

from .recipe_tags import SOFT_DISH_NAMES
from .storage import MEALS, NUTRIENTS, Invalid


MEAL_NAMES = dict(zip(MEALS, ("早餐", "午餐", "晚餐")))
MEAL_SHARES = dict(zip(MEALS, (0.28, 0.38, 0.34)))
MEAL_SIZE_WEIGHTS = {"smaller": 0.75, "larger": 1.25}
PORTIONS = (0.5, 0.75, 1, 1.25, 1.5, 1.75, 2)
DIET_EXCLUSIONS = {
    "vegetarian": {"meat", "seafood"},
    "vegan": {"meat", "seafood", "egg", "dairy", "honey"},
}


@dataclass
class Choice:
    dish: dict
    portion: float
    nutrients: tuple[int, ...]
    cost: float
    hits: int


def matches_group(group, dish_id, ingredient_ids):
    return dish_id in group.get("dish_ids", ()) or bool(ingredient_ids.intersection(group.get("ids", ())))


def nutrient_limits(requested):
    return [
        (NUTRIENTS.index(key),
         ceil(limits["min"] * 10 - 1e-8) if limits["min"] is not None else 0,
         floor(limits["max"] * 10 + 1e-8) if limits["max"] is not None else float("inf"))
        for key, limits in requested.items()
    ]


def preferred_gap(nutrients, limits):
    return sum(
        max(low - nutrients[index], nutrients[index] - high, 0) / (
            high if 0 < high < float("inf") else max(low, 1)
        )
        for index, low, high in limits
    )


def meal_share_targets(meals):
    # Keep the daily target. Move energy to or from meals with no size request.
    explicit = {meal: MEAL_SHARES[meal] * MEAL_SIZE_WEIGHTS[prefs["portion_size"]]
                for meal, prefs in meals.items() if prefs.get("portion_size")}
    if not explicit:
        return MEAL_SHARES
    remaining = {meal: share for meal, share in MEAL_SHARES.items() if meal not in explicit}
    allocated = sum(explicit.values())
    if not remaining:
        return {meal: share / allocated for meal, share in explicit.items()}
    scale = (1 - allocated) / sum(remaining.values())
    return {**{meal: share * scale for meal, share in remaining.items()}, **explicit}


def meets_energy_preference(size, actual, target):
    return actual <= target if size == "smaller" else actual >= target


def semantic_cost(dish, groups):
    """Candidate IDs are ranking signals only. Compare within the dish's own meal."""
    cost = 0.0
    for group in groups:
        if dish["meal"] not in group["candidate_meals"]:
            continue
        if dish["id"] not in group["dish_ids"]:
            cost += 0.85
        else:
            # Prefer the model's ordering, but don't treat it as a calibrated probability.
            cost += 0.18 * group["dish_ids"].index(dish["id"]) / max(1, len(group["dish_ids"]) - 1)
    return cost


def build_options(catalog, goal_energy, intent, recent, food_groups):
    meals = intent.get("meals", {})
    shares = meal_share_targets(meals)
    options = {meal: [] for meal in MEALS}
    limits_by_meal = {meal: nutrient_limits(meals.get(meal, {}).get("nutrients", {})) for meal in MEALS}
    preferences_by_meal = {meal: nutrient_limits(meals.get(meal, {}).get("nutrient_targets", {})) for meal in MEALS}
    global_diet = intent.get("diet") or ("vegetarian" if intent.get("vegetarian") else None)
    eligible_count = 0
    for dish in catalog:
        meal = dish["meal"]
        prefs = meals.get(meal, {})
        ingredients = dish["ingredients"]
        ingredient_ids = {item["id"] for item in ingredients}
        excluded = set(intent["excluded_ids"]) | set(prefs.get("excluded_ids", ()))
        excluded_dishes = set(intent.get("excluded_dish_ids", ())) | set(prefs.get("excluded_dish_ids", ()))
        if excluded & ingredient_ids or dish["id"] in excluded_dishes:
            continue
        categories = {item["category"] for item in ingredients}
        if categories & (DIET_EXCLUSIONS.get(global_diet, set()) | DIET_EXCLUSIONS.get(prefs.get("diet"), set())):
            continue
        if (intent["no_spicy"] or prefs.get("no_spicy")) and dish["flavor"] == "微辣":
            continue
        if any(not matches_group(group, dish["id"], ingredient_ids) for group in prefs.get("require", ())):
            continue

        hits = sum(1 << i for i, group in enumerate(food_groups) if matches_group(group, dish["id"], ingredient_ids))
        flavor = prefs.get("flavor") or intent["flavor"]
        prefer_cost = 0.28 * sum(not matches_group(group, dish["id"], ingredient_ids) for group in prefs.get("prefer", ()))
        prefer_cost += 0.28 * sum(
            matches_group(group, dish["id"], ingredient_ids) for group in intent.get("avoid", []) + prefs.get("avoid", [])
        )
        wants_soft = intent.get("soft_texture") or prefs.get("soft_texture")
        if wants_soft and dish["name"] not in SOFT_DISH_NAMES:
            prefer_cost += 0.55
        repetition_weight = 0.21 if intent.get("more_variety") or prefs.get("more_variety") else 0.075
        flavor_weight = 0.32 if prefs.get("flavor") else 0.085
        semantic_groups = intent.get("semantic_preferences", []) + prefs.get("semantic_preferences", [])
        base_cost = (prefer_cost + semantic_cost(dish, semantic_groups)
                     + 0.10 * ("catalog_meal" in dish)
                     + flavor_weight * (dish["flavor"] != flavor)
                     + repetition_weight * min(recent.get(dish["id"], 0), 4))
        if dish["kcal"] and prefs.get("high_protein"):
            base_cost += max(0, 0.25 - 4 * dish["protein"] / dish["kcal"])
        if dish["kcal"] and prefs.get("low_fat"):
            base_cost += max(0, 9 * dish["fat"] / dish["kcal"] - 0.25)
        oil = sum(item["grams"] for item in ingredients if item["category"] == "oil")
        oil_cost = 0.006 * oil if intent.get("light_oil") or prefs.get("light_oil") else 0
        carbs_cost = 1.4 * 4 * dish["carbs"] / goal_energy if prefs.get("low_carb") else 0
        meal_size = prefs.get("portion_size")
        default_size = intent.get("portion_size")
        preferred_portion = {"smaller": 0.75, "larger": 1.5}.get(meal_size or default_size, 1)
        portion_weight = 0.12 if meal_size else (0.14 if default_size else 0.20)
        previous_count = len(options[meal])
        for portion in PORTIONS:
            # Store the same tenths displayed for each meal, so aggregate targets and
            # the displayed daily totals are checked against the same quantities.
            nutrients = tuple(round(dish[key] * portion * 10) for key in NUTRIENTS)
            if any(not low <= nutrients[i] <= high for i, low, high in limits_by_meal[meal]):
                continue
            share = nutrients[0] / (goal_energy * 10)
            size_gap = abs(share - shares[meal])
            size_cost = 1.2 * size_gap if meal_size and not meets_energy_preference(meal_size, share, shares[meal]) else 0
            cost = (base_cost + (oil_cost + carbs_cost) * portion + 0.9 * size_gap + size_cost
                    + portion_weight * abs(portion - preferred_portion)
                    + 0.10 * (portion != 1)
                    + 2 * preferred_gap(nutrients, preferences_by_meal[meal]))
            options[meal].append(Choice(dish, portion, nutrients, cost, hits))
        eligible_count += len(options[meal]) > previous_count
    for choices in options.values():
        choices.sort(key=lambda choice: choice.cost)
    return options, eligible_count


def find_combination(options, targets, required_mask, preferred_mask):
    preferred = targets.get("preferred_ranges", {})
    bands = []
    for key in NUTRIENTS:
        limits = preferred.get(key, targets["ranges"][key])
        low = limits["min"] * 10 if limits["min"] is not None else 0
        high = limits["max"] * 10 if limits["max"] is not None else float("inf")
        divisor = max(1, high if high != float("inf") else low)
        bands.append((round(low, 8), round(high, 8), (2 if key == "kcal" else 1) / divisor))
    goal = targets["energy_center"] * 10
    strict = nutrient_limits(targets.get("requested_ranges", {}))
    breakfasts, lunches, dinners = (options[meal] for meal in MEALS)
    d_min = tuple(map(min, zip(*(choice.nutrients for choice in dinners))))
    d_max = tuple(map(max, zip(*(choice.nutrients for choice in dinners))))
    d_mask = 0
    for choice in dinners:
        d_mask |= choice.hits

    best = None
    best_score = (float("inf"), float("inf"))
    checked = 0
    for breakfast in breakfasts:
        # Sorted costs and non-negative remaining penalties provide an exact
        # lower bound once a zero nutritional-gap combination has been found.
        if best_score[0] == 0 and breakfast.cost + lunches[0].cost + dinners[0].cost >= best_score[1]:
            break
        for lunch in lunches:
            pair_cost = breakfast.cost + lunch.cost
            if best_score[0] == 0 and pair_cost + dinners[0].cost >= best_score[1]:
                break
            pair_hits = breakfast.hits | lunch.hits
            possible_hits = pair_hits | d_mask
            if possible_hits & required_mask != required_mask:
                continue
            pair = tuple(a + b for a, b in zip(breakfast.nutrients, lunch.nutrients))
            if any(pair[i] + d_max[i] < low or pair[i] + d_min[i] > high for i, low, high in strict):
                continue

            # Best possible score for this pair. Each bound is optimistic about
            # dinner, so pruning cannot discard a better combination.
            gap_bound = sum(
                weight * max(low - (p + hi), p + lo - high, 0)
                for p, lo, hi, (low, high, weight) in zip(pair, d_min, d_max, bands)
            )
            preference_bound = 0.18 * (preferred_mask & ~possible_hits).bit_count()
            energy_bound = 1.8 * max(goal - pair[0] - d_max[0], pair[0] + d_min[0] - goal, 0) / goal
            if (gap_bound, pair_cost + dinners[0].cost + energy_bound + preference_bound) >= best_score:
                continue

            for dinner in dinners:
                cost = pair_cost + dinner.cost
                if gap_bound == best_score[0] and cost + energy_bound + preference_bound >= best_score[1]:
                    break
                hits = pair_hits | dinner.hits
                if hits & required_mask != required_mask:
                    continue
                totals = tuple(a + b for a, b in zip(pair, dinner.nutrients))
                if any(not low <= totals[i] <= high for i, low, high in strict):
                    continue
                checked += 1
                repeats = 3 - len({breakfast.dish["id"], lunch.dish["id"], dinner.dish["id"]})
                fit = cost + 1.8 * abs(totals[0] - goal) / goal + 0.18 * (preferred_mask & ~hits).bit_count() + 0.16 * repeats
                if best_score[0] == 0 and fit >= best_score[1]:
                    continue
                gap = sum(weight * max(low - value, value - high, 0)
                          for value, (low, high, weight) in zip(totals, bands))
                score = (gap, fit)
                if score < best_score:
                    best_score = score
                    best = (breakfast, lunch, dinner, totals)
    return best, checked


def plan_meals(catalog, targets, intent, recent):
    required = intent.get("require", [])
    preferred = intent.get("prefer", [])
    options, eligible_count = build_options(catalog, targets["energy_center"], intent, recent, required + preferred)
    # A dish's usual meal category is not a dietary restriction. Only when a
    # meal has no hard-compatible options, look for an existing recipe from
    # the other meal categories; run the exact same strict filters again.
    alternates = [meal for meal, choices in options.items() if not choices]
    if alternates:
        cross_catalog = [
            dict(dish, meal=meal, catalog_meal=dish["meal"])
            for meal in alternates for dish in catalog if dish["meal"] != meal
        ]
        cross_options, _ = build_options(cross_catalog, targets["energy_center"], intent, recent, required + preferred)
        for meal in alternates:
            options[meal] = cross_options[meal]
        eligible_count = len({c.dish["id"] for choices in options.values() for c in choices})
    missing = [MEAL_NAMES[meal] for meal, choices in options.items() if not choices]
    if missing:
        raise Invalid(f"{'、'.join(missing)}在全菜库中没有符合硬性条件的配方与用量。请确认该餐的忌口、必选项或营养范围。")

    required_mask = (1 << len(required)) - 1
    preferred_mask = ((1 << len(preferred)) - 1) << len(required)
    best, checked = find_combination(options, targets, required_mask, preferred_mask)
    if best is None:
        strict_requirements = []
        if required:
            strict_requirements.append("必选项（" + "、".join(group["name"] for group in required) + "）")
        if targets.get("requested_ranges"):
            strict_requirements.append("指定营养区间")
        raise Invalid("符合忌口的菜品暂时无法同时满足" + "和".join(strict_requirements) + "。请确认这些条件是否可以调整。")

    by_meal = intent.get("meals", {})
    shares = meal_share_targets(by_meal)
    size_preferences = {}
    for meal, prefs in by_meal.items():
        if size := prefs.get("portion_size"):
            target = round(targets["energy_center"] * shares[meal], 1)
            candidate_dishes = {
                choice.dish["id"] for choice in options[meal]
                if meets_energy_preference(size, choice.nutrients[0] / 10, target)
            }
            size_preferences[meal] = {
                "target_kcal": target,
                "usual_kcal": round(targets["energy_center"] * MEAL_SHARES[meal], 1),
                "candidate_dishes": len(candidate_dishes),
            }

    meals = []
    for choice in best[:3]:
        dish, portion = choice.dish, choice.portion
        meals.append({
            "dish_id": dish["id"], "name": dish["name"], "meal": dish["meal"], "flavor": dish["flavor"],
            "description": dish["description"], "portions": portion,
            "catalog_meal": dish.get("catalog_meal", dish["meal"]),
            "standard_grams": dish["grams"], "grams": round(dish["grams"] * portion, 1),
            "soft_texture": dish["name"] in SOFT_DISH_NAMES,
            "image_url": dish["image_url"], "nutrients": dict(zip(NUTRIENTS, (value / 10 for value in choice.nutrients))),
            "ingredients": [{"name": item["name"], "id": item["id"], "grams": round(item["grams"] * portion, 1)}
                            for item in dish["ingredients"]],
            "recent_count": recent.get(dish["id"], 0),
        })
    totals = dict(zip(NUTRIENTS, (value / 10 for value in best[3])))
    deviations = [
        {"key": key, "label": band["label"], "unit": band["unit"], "actual": totals[key],
         "min": band["min"], "max": band["max"]}
        for key, band in targets["ranges"].items() if not band["min"] <= totals[key] <= band["max"]
    ]
    return {
        "status": "closest" if deviations else "matched", "meals": meals, "totals": totals,
        "deviations": deviations, "size_preferences": size_preferences,
        "search": {"eligible_dishes": eligible_count, "combinations": checked, "alternate_meals": alternates},
    }
