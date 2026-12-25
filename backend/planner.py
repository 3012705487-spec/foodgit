"""Select three catalog dishes and portions under the validated meal constraints."""
from dataclasses import dataclass
from copy import deepcopy
from math import ceil, floor

from .recipe_tags import SOFT_DISH_NAMES
from .storage import MEALS, NUTRIENTS, Invalid


MEAL_NAMES = dict(zip(MEALS, ("早餐", "午餐", "晚餐")))
MEAL_SHARES = dict(zip(MEALS, (0.28, 0.38, 0.34)))
MEAL_SIZE_WEIGHTS = {"smaller": 0.75, "larger": 1.25}
PORTIONS = (0.5, 0.75, 1, 1.25, 1.5, 1.75, 2)
ENERGY_CENTER_WEIGHT = 8.0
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
    missed: int = 0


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
        if prefs.get("skip_meal"):
            continue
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
            missing_foods = sum(not matches_group(group, dish["id"], ingredient_ids)
                                for group in prefs.get("explicit_food_preferences", prefs.get("prefer", ())))
            # Explicit, verifiable per-meal preferences are counted individually;
            # the default profile taste and inferred semantic signals remain ranking costs.
            missed = (missing_foods + int(bool(prefs.get("flavor")) and dish["flavor"] != prefs["flavor"])
                      + int(bool(prefs.get("soft_texture")) and dish["name"] not in SOFT_DISH_NAMES)
                      + int(bool(meal_size) and not meets_energy_preference(meal_size, nutrients[0] / 10,
                                                round(goal_energy * shares[meal], 1)))
                      + sum(matches_group(group, dish["id"], ingredient_ids) for group in prefs.get("avoid", ())))
            options[meal].append(Choice(dish, portion, nutrients, cost, hits, missed))
        eligible_count += len(options[meal]) > previous_count
    for meal, prefs in meals.items():
        if prefs.get("skip_meal"):
            # Internal search sentinel only; it never becomes a persisted dish,
            # nor a recipe or a nutrition recommendation.
            options[meal] = [Choice({"id": None, "meal": meal, "name": "未安排", "ingredients": []},
                                    0, (0, 0, 0, 0), 0, 0, 0)]
    for choices in options.values():
        choices.sort(key=lambda choice: (choice.missed, choice.cost))
    return options, eligible_count


def scoring_context(targets):
    preferred = targets.get("preferred_ranges", {})
    bands = []
    for key in NUTRIENTS:
        limits = preferred.get(key, targets["ranges"][key])
        low = limits["min"] * 10 if limits["min"] is not None else 0
        high = limits["max"] * 10 if limits["max"] is not None else float("inf")
        divisor = max(1, high if high != float("inf") else low)
        bands.append((round(low, 8), round(high, 8), (5 if key == "kcal" else 1) / divisor))
    goal = targets["energy_center"] * 10
    strict = nutrient_limits(targets.get("requested_ranges", {}))
    return bands, goal, strict


def repeated_dishes(choices):
    ids = [c.dish["id"] for c in choices if c.dish["id"] is not None]
    return len(ids) - len(set(ids))


def assess_combination(choices, context, required_mask, preferred_mask):
    bands, goal, strict = context
    hits = 0
    for choice in choices:
        hits |= choice.hits
    totals = tuple(sum(c.nutrients[i] for c in choices) for i in range(len(NUTRIENTS)))
    if hits & required_mask != required_mask or any(not low <= totals[i] <= high for i, low, high in strict):
        return None
    misses = sum(c.missed for c in choices) + (preferred_mask & ~hits).bit_count()
    gap = sum(weight * max(low - value, value - high, 0)
              for value, (low, high, weight) in zip(totals, bands))
    fit = sum(c.cost for c in choices) + ENERGY_CENTER_WEIGHT * abs(totals[0] - goal) / goal + 0.16 * repeated_dishes(choices)
    return (misses, gap, fit)


def find_combination(options, targets, required_mask, preferred_mask):
    bands, goal, strict = scoring_context(targets)
    breakfasts, lunches, dinners = (options[meal] for meal in MEALS)
    d_min = tuple(map(min, zip(*(choice.nutrients for choice in dinners))))
    d_max = tuple(map(max, zip(*(choice.nutrients for choice in dinners))))
    d_mask = 0
    for choice in dinners:
        d_mask |= choice.hits

    best = None
    best_score = (float("inf"), float("inf"), float("inf"))
    checked = 0
    l_min_miss = min(c.missed for c in lunches)
    d_min_miss = min(c.missed for c in dinners)
    l_min_cost = min(c.cost for c in lunches)
    d_min_cost = min(c.cost for c in dinners)
    for breakfast in breakfasts:
        if breakfast.missed + l_min_miss + d_min_miss > best_score[0]:
            break
        if best_score[:2] == (0, 0) and breakfast.cost + l_min_cost + d_min_cost >= best_score[2]:
            break
        for lunch in lunches:
            pair_missing = breakfast.missed + lunch.missed
            if pair_missing + d_min_miss > best_score[0]:
                break
            pair_cost = breakfast.cost + lunch.cost
            if best_score[:2] == (0, 0) and pair_cost + d_min_cost >= best_score[2]:
                break
            pair_hits = breakfast.hits | lunch.hits
            possible_hits = pair_hits | d_mask
            if possible_hits & required_mask != required_mask:
                continue
            pair = tuple(a + b for a, b in zip(breakfast.nutrients, lunch.nutrients))
            if any(pair[i] + d_max[i] < low or pair[i] + d_min[i] > high for i, low, high in strict):
                continue
            # All bounds are optimistic. Explicit meal-local preferences count
            # separately; unspecified daily preferences need one matching meal.
            missing_bound = pair_missing + d_min_miss + (preferred_mask & ~possible_hits).bit_count()
            gap_bound = sum(weight * max(low - (p + hi), p + lo - high, 0)
                            for p, lo, hi, (low, high, weight) in zip(pair, d_min, d_max, bands))
            energy_bound = ENERGY_CENTER_WEIGHT * max(goal - pair[0] - d_max[0], pair[0] + d_min[0] - goal, 0) / goal
            if (missing_bound, gap_bound, pair_cost + d_min_cost + energy_bound) >= best_score:
                continue

            for dinner in dinners:
                local_missing = pair_missing + dinner.missed
                if local_missing > best_score[0]:
                    break
                cost = pair_cost + dinner.cost
                # The remaining dinners are sorted by (missing, cost).
                if (local_missing + (preferred_mask & ~possible_hits).bit_count() == best_score[0]
                        and gap_bound == best_score[1] and cost + energy_bound >= best_score[2]):
                    break
                hits = pair_hits | dinner.hits
                if hits & required_mask != required_mask:
                    continue
                missing = local_missing + (preferred_mask & ~hits).bit_count()
                if missing > best_score[0]:
                    continue
                totals = tuple(a + b for a, b in zip(pair, dinner.nutrients))
                if any(not low <= totals[i] <= high for i, low, high in strict):
                    continue
                checked += 1
                repeats = repeated_dishes((breakfast, lunch, dinner))
                fit = cost + ENERGY_CENTER_WEIGHT * abs(totals[0] - goal) / goal + 0.16 * repeats
                if missing == best_score[0] and best_score[1] == 0 and fit >= best_score[2]:
                    continue
                gap = sum(weight * max(low - value, value - high, 0)
                          for value, (low, high, weight) in zip(totals, bands))
                score = (missing, gap, fit)
                if score < best_score:
                    best_score = score
                    best = (breakfast, lunch, dinner, totals)
    return best, checked


def plan_meals(catalog, targets, intent, recent, *, fixed=None, replacing=None):
    fixed = fixed or {}
    required = intent.get("require", [])
    preferred = intent.get("prefer", [])
    by_meal = intent.get("meals", {})
    skipped = [m for m in MEALS if by_meal.get(m, {}).get("skip_meal")]
    if len(skipped) == len(MEALS):
        raise Invalid("所有餐次都未安排，没有需要生成的餐食。请至少选择一个需要规划的餐次。")
    for meal in skipped:
        prefs = by_meal[meal]
        if prefs.get("require") or any((bounds.get("min") or 0) > 0 for bounds in prefs.get("nutrients", {}).values()):
            raise Invalid(f"{MEAL_NAMES[meal]}同时要求不安排及必选菜品或正数营养下限，请确认。")
    # A partial plan keeps each active meal's usual allocation. This is a
    # planning coverage choice, not a reduced daily nutrition recommendation.
    # Explicit daily hard bounds remain hard; original daily targets are kept
    # for the user's display and independent review.
    shares = meal_share_targets(by_meal)
    search_targets = targets
    if skipped:
        fraction = sum(shares[m] for m in MEALS if m not in skipped)
        search_targets = deepcopy(targets)
        search_targets["energy_center"] = max(1, targets["energy_center"] * fraction)
        for key, band in search_targets["ranges"].items():
            if key not in targets.get("requested_ranges", {}):
                band["min"] *= fraction
                band["max"] *= fraction
    options, eligible_count = build_options(catalog, targets["energy_center"], intent, recent, required + preferred)
    # A dish's usual meal category is not a dietary restriction. Only when a
    # meal has no hard-compatible options, look for an existing recipe from
    # the other meal categories; run the exact same strict filters again.
    alternates = [meal for meal, choices in options.items()
                  if meal not in skipped and (not choices or min(c.missed for c in choices) > 0)]
    if alternates:
        cross_catalog = [
            dict(dish, meal=meal, catalog_meal=dish["meal"])
            for meal in alternates for dish in catalog if dish["meal"] != meal
        ]
        cross_options, _ = build_options(cross_catalog, targets["energy_center"], intent, recent, required + preferred)
        for meal in alternates:
            existing = options[meal]
            cross = cross_options[meal]
            if not existing:
                options[meal] = cross
            elif cross:
                best_native = min(c.missed for c in existing)
                options[meal] = sorted(existing + [c for c in cross if c.missed < best_native],
                                       key=lambda c: (c.missed, c.cost))
        eligible_count = len({c.dish["id"] for choices in options.values() for c in choices if c.dish["id"] is not None})
    if replacing:
        changed_meal, old_dish = replacing
        # Allow compatible recipes from the whole catalog for the selected meal.
        # Other meals (including their amounts) are fixed variables.
        variants = [dict(d, meal=changed_meal, catalog_meal=d["meal"])
                    for d in catalog if d["meal"] != changed_meal and d["id"] != old_dish]
        cross, _ = build_options(variants, targets["energy_center"], intent, recent, required + preferred)
        choices = [c for c in options[changed_meal] if c.dish["id"] != old_dish] + cross[changed_meal]
        options[changed_meal] = sorted(choices, key=lambda c: (c.missed, c.cost))
        if cross[changed_meal] and changed_meal not in alternates:
            alternates.append(changed_meal)
        recipes = {d["id"]: d for d in catalog}
        for meal, previous in fixed.items():
            recipe = recipes.get(previous["dish_id"])
            if recipe is None:
                raise Invalid(f"{MEAL_NAMES[meal]}原菜品已不存在，请重新生成整份方案。")
            if recipe["meal"] != meal:
                recipe = dict(recipe, meal=meal, catalog_meal=recipe["meal"])
                if meal not in alternates:
                    alternates.append(meal)
            candidate_options, _ = build_options([recipe], targets["energy_center"], intent, recent, required + preferred)
            locked = [c for c in candidate_options[meal] if c.portion == previous["portions"]]
            if not locked:
                raise Invalid(f"{MEAL_NAMES[meal]}已锁定的菜品不再满足限制条件，请重新生成整份方案。")
            options[meal] = locked
        eligible_count = len({c.dish["id"] for choices in options.values() for c in choices
                              if c.dish["id"] is not None})
    missing = [MEAL_NAMES[meal] for meal, choices in options.items() if not choices]
    if missing and replacing:
        raise Invalid(f"{MEAL_NAMES[replacing[0]]}没有其他符合原要求的菜品，原方案保持不变。")
    if missing:
        raise Invalid(f"{'、'.join(missing)}在全菜库中没有符合硬性条件的配方与用量。请确认该餐的忌口、必选项或营养范围。")

    required_mask = (1 << len(required)) - 1
    preferred_mask = ((1 << len(preferred)) - 1) << len(required)
    best, checked = find_combination(options, search_targets, required_mask, preferred_mask)
    if best is None and replacing:
        raise Invalid("固定其他餐次后，没有能同时满足原有硬性条件的替换方案，原方案保持不变。")
    if best is None:
        strict_requirements = []
        if required:
            strict_requirements.append("必选项（" + "、".join(group["name"] for group in required) + "）")
        if targets.get("requested_ranges"):
            strict_requirements.append("指定营养区间")
        raise Invalid("符合忌口的菜品暂时无法同时满足" + "和".join(strict_requirements) + "。请确认这些条件是否可以调整。")

    size_preferences = {}
    for meal, prefs in by_meal.items():
        if meal not in skipped and (size := prefs.get("portion_size")):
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

    # Facts used by the explanation layer. Counts use distinct catalog recipes
    # that passed the hard per-meal filters (not the number of portion variants).
    meal_evidence = {}
    context = scoring_context(search_targets)
    selected = list(best[:3])
    chosen_score = assess_combination(selected, context, required_mask, preferred_mask)
    for index, (meal, choices) in enumerate(options.items()):
        if meal in skipped:
            meal_evidence[meal] = {"target_kcal": 0, "eligible_dishes": 0, "global_food_candidates": []}
            continue
        stats = []
        for group in intent.get("prefer", []) + intent.get("require", []):
            matching = [c for c in choices if matches_group(
                group, c.dish["id"], {i["id"] for i in c.dish["ingredients"]})]
            entry = {"name": group["name"], "candidate_count": len({c.dish["id"] for c in matching})}
            if matching and not matches_group(group, selected[index].dish["id"],
                                             {i["id"] for i in selected[index].dish["ingredients"]}):
                # If a day-level item appears exactly once, explicitly compare
                # moving it to the other meal while keeping the third fixed.
                # This is a stronger explanation than simply adding it twice.
                matched_indices = [
                    i for i, c in enumerate(selected)
                    if matches_group(group, c.dish["id"], {item["id"] for item in c.dish["ingredients"]})]
                move = len(matched_indices) == 1
                alternatives = []
                move_info = {}
                if move:
                    source_index = matched_indices[0]
                    source_meal = MEALS[source_index]
                    replacements = [
                        c for c in options[source_meal] if not matches_group(
                            group, c.dish["id"], {item["id"] for item in c.dish["ingredients"]})]
                    move_info = {"comparison": "move", "source_meal": source_meal}
                    if replacements:
                        constrained = {m: [selected[i]] for i, m in enumerate(MEALS)}
                        constrained[meal] = matching
                        constrained[source_meal] = replacements
                        trial, _ = find_combination(constrained, search_targets, required_mask, preferred_mask)
                        if trial is not None:
                            score = assess_combination(trial[:3], context, required_mask, preferred_mask)
                            alternatives.append((score, trial[index]))
                            move_info["source_replacement"] = trial[source_index].dish["name"]
                else:
                    for candidate in matching:
                        trial = selected.copy()
                        trial[index] = candidate
                        score = assess_combination(trial, context, required_mask, preferred_mask)
                        if score is not None:
                            alternatives.append((score, candidate))
                if alternatives:
                    score, candidate = min(alternatives, key=lambda pair: pair[0])
                    if score[0] > chosen_score[0]:
                        reason = "more_explicit_misses"
                    elif score[1] > chosen_score[1] + 1e-8:
                        reason = "larger_nutrition_gap"
                    elif score[2] > chosen_score[2] + 1e-8:
                        reason = "higher_combination_cost"
                    else:
                        reason = "no_advantage"
                    entry["alternative"] = {"name": candidate.dish["name"],
                                            "kcal": candidate.nutrients[0] / 10, "reason": reason, **move_info}
                else:
                    entry["alternative"] = {"reason": "hard_conflict", **move_info}
            stats.append(entry)
        meal_evidence[meal] = {
            "target_kcal": round(targets["energy_center"] * shares[meal], 1),
            "eligible_dishes": len({c.dish["id"] for c in choices}),
            "global_food_candidates": stats,
        }

    meals = []
    for choice in best[:3]:
        dish, portion = choice.dish, choice.portion
        if dish["id"] is None:
            continue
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
    # No silent changes to locked dishes, even if the admin recently edited a recipe.
    for index, meal in enumerate(meals):
        previous = fixed.get(meal["meal"])
        if previous is None:
            continue
        stable = ("dish_id", "name", "meal", "flavor", "portions", "catalog_meal",
                  "standard_grams", "grams", "soft_texture", "nutrients", "ingredients")
        if any(meal.get(k) != previous.get(k) for k in stable):
            raise Invalid(f"{MEAL_NAMES[meal['meal']]}原菜品数据已有更新，请重新生成整份方案。")
        meals[index] = deepcopy(previous)
    totals = dict(zip(NUTRIENTS, (value / 10 for value in best[3])))
    deviations = [
        {"key": key, "label": band["label"], "unit": band["unit"], "actual": totals[key],
         "min": band["min"], "max": band["max"]}
        for key, band in targets["ranges"].items() if not band["min"] <= totals[key] <= band["max"]
    ]
    return {
        "status": "partial" if skipped else ("closest" if deviations else "matched"), "meals": meals, "totals": totals,
        "skipped_meals": skipped,
        "deviations": deviations, "size_preferences": size_preferences, "meal_evidence": meal_evidence,
        "search": {"eligible_dishes": eligible_count, "combinations": checked, "alternate_meals": alternates},
    }
