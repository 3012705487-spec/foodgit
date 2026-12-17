"""Coordinate intent interpretation, nutrition targets, planning and explanations."""
from datetime import date, timedelta
import re

from .intents import (
    DietIntent, FoodVocabulary, MEAL_MARKERS, MealIntent, NO_ALLERGY, NutrientRequest, PREFERENCE_FLAGS, SELECTOR_FIELDS,
    UnresolvedCondition, interpret_locally, strip_lead_in,
)
from .nutrition import LABELS, apply_requested_ranges, calculate_targets
from .plan_review import review_plan
from .planner import MEAL_NAMES, matches_group, meets_energy_preference, plan_meals
from .recipe_tags import RecipeVocabulary
from .request_contract import has_conditions, request_clauses
from .storage import Invalid


HARD_CUE = re.compile(r"过敏|不耐受|忌口|不能(?:吃|喝|碰|有)|不(?:吃|喝|碰|放|加|含)|不要(?:吃|放|加|有)|"
                      r"别(?:吃|放|加|碰)|避开|排除|必须|一定要|务必|不得|至少|最多|不超过|"
                      r"不低于|不高于|以内|以下|以上|全素|蛋奶素|只吃|受不了|碰不了|得有|得吃|"
                      r"\ballerg\w*\b|\bmust\b|\bdo not (?:eat|include)\b", re.IGNORECASE)
SOFT_CUE = re.compile(r"尽量|最好|优先|如果可以|左右|大概|差不多")
REQUEST_CUE = re.compile(r"吃|喝|餐|口味|营养|热量|偏好|想|希望|食谱|搭配")
SCOPE_CUE = re.compile(r"全天|全日|每天|一天|日总|三餐都|所有餐次")
MULTI_DAY = re.compile(r"(?:安排|规划|制定|生成|做|给(?:我)?)(?:一份|个|一下)?(?:接下来|未来|连续)?(?:[2-9]|十|两|二|三|四|五|六|七|八|九)天")


def merge_preferences(local, remote, scope="全天"):
    nutrients = {**remote.nutrients, **local.nutrients}
    for key in local.nutrients.keys() & remote.nutrients.keys():
        bounds = (local.nutrients[key], remote.nutrients[key])
        low = max((bound.min for bound in bounds if bound.min is not None), default=None)
        high = min((bound.max for bound in bounds if bound.max is not None), default=None)
        if low is not None and high is not None and low > high:
            raise Invalid(f"{scope}的{LABELS[key][0]}上下界互相冲突，请确认数值。")
        nutrients[key] = NutrientRequest(min=low, max=high)
    return {
        "flavor": local.flavor or remote.flavor,
        "diet": "vegan" if "vegan" in {local.diet, remote.diet} else local.diet or remote.diet,
        "portion_size": local.portion_size or remote.portion_size,
        "nutrients": nutrients,
        "nutrient_targets": {**remote.nutrient_targets, **local.nutrient_targets},
        "require_any": local.require_any + [choice for choice in remote.require_any if choice not in local.require_any],
        **{key: list(dict.fromkeys(getattr(local, key) + getattr(remote, key))) for key in SELECTOR_FIELDS},
        **{key: getattr(local, key) or getattr(remote, key) for key in PREFERENCE_FLAGS},
    }


def combined_intent(local, remote):
    meals = {**remote.meals, **local.meals}
    for meal in local.meals.keys() & remote.meals.keys():
        meals[meal] = local.meals[meal].model_copy(
            update=merge_preferences(local.meals[meal], remote.meals[meal], MEAL_NAMES[meal])
        )
    return remote.model_copy(update={
        **merge_preferences(local, remote), "goal": local.goal or remote.goal,
        "balanced_energy": local.balanced_energy or remote.balanced_energy, "meals": meals,
        "unresolved": local.unresolved + [condition for condition in remote.unresolved if condition not in local.unresolved],
        "clarify": list(dict.fromkeys(local.clarify + remote.clarify)),
    })


def literal_hard_request(text):
    if re.search(r"过敏|不耐受|不能吃|不能碰|忌口|必须|务必|不得|一定要", text):
        return True
    return bool(HARD_CUE.search(text) and not SOFT_CUE.search(text))


def each_scope(intent):
    yield "day", intent
    yield from intent.meals.items()


def hard_facts(intent, *, scoped, foods, recipes):
    facts = set()
    for scope, prefs in each_scope(intent):
        location = scope if scoped else ""
        for key in ("no_spicy", "diet"):
            if value := getattr(prefs, key):
                facts.add((location, key, value))
        for key in ("exclude", "exclude_dishes", "require", "require_dishes"):
            vocabulary = recipes if key.endswith("_dishes") else foods
            for term in getattr(prefs, key):
                ids = tuple(sorted(vocabulary.ids.get(term, ())))
                facts.add((location, key, ids or term))
        for group in prefs.require_any:
            ingredient_ids = tuple(sorted({i for term in group.foods for i in foods.ids.get(term, ())}))
            dish_ids = tuple(sorted({i for term in group.dishes for i in recipes.ids.get(term, ())}))
            facts.add((location, "require_any", ingredient_ids, dish_ids))
        for nutrient, bounds in prefs.nutrients.items():
            facts.add((location, nutrient, bounds.min, bounds.max))
    return facts


def local_is_grounded(intent, foods, recipes):
    for _, prefs in each_scope(intent):
        if any(term not in foods.ids for term in prefs.exclude + prefs.require):
            return False
        if any(term not in recipes.ids for term in prefs.exclude_dishes + prefs.require_dishes):
            return False
        if any(
                any(term not in foods.ids for term in group.foods)
                or any(term not in recipes.ids for term in group.dishes)
                for group in prefs.require_any):
            return False
    return not intent.clarify and has_conditions(intent)


def clause_issue(text, answer, *, partial=False):
    excerpt = text[:140]
    evidence = text
    if partial and answer.unresolved_text and answer.unresolved_text in text:
        excerpt = answer.unresolved_text
        start = text.index(excerpt)
        prefix = re.search(r"(?:必须|务必|一定要|不得)\s*$", text[:start])
        evidence = (prefix.group() if prefix else "") + excerpt
    return UnresolvedCondition(
        text=excerpt, reason=answer.reason, required=answer.required or literal_hard_request(evidence),
    )


def decide_clause(text, answer, foods, recipes):
    """Accept a grounded interpretation, fall back on a verified local one, or expose the gap."""
    local = interpret_locally(text, foods, recipes)
    certain = local_is_grounded(local, foods, recipes)
    strict = literal_hard_request(text)
    excerpt = text[:140]
    if NO_ALLERGY.fullmatch(strip_lead_in(text)):
        return DietIntent(), "context", "local"
    if MULTI_DAY.search(text):
        issue = UnresolvedCondition(text=excerpt, reason="unsupported_scope", required=True)
        return DietIntent(unresolved=[issue]), "unresolved", "local"
    if any(issue.required for issue in local.unresolved):
        return local, "unresolved", "local"
    if re.search(r"过敏|不耐受", text) and any(
            name not in foods.ids for _, prefs in each_scope(local) for name in prefs.exclude):
        return local, "unresolved", "local"
    if answer and answer.intent is not None and answer.status != "context":
        candidate = answer.intent
        scoped = bool(MEAL_MARKERS.search(text) or SCOPE_CUE.search(text) or re.search(r"过敏|不耐受", text))
        local_facts = hard_facts(local, scoped=scoped, foods=foods, recipes=recipes)
        candidate_facts = hard_facts(candidate, scoped=scoped, foods=foods, recipes=recipes)
        if certain and (local_facts != candidate_facts or candidate.clarify):
            return local, "applied", "local"
        if not strict or candidate_facts or any(issue.required for issue in candidate.unresolved):
            if answer.status == "unresolved":
                issue = clause_issue(text, answer, partial=True)
                candidate = candidate.model_copy(update={"unresolved": [*candidate.unresolved, issue]})
            elif local.unresolved:
                candidate = candidate.model_copy(update={"unresolved": [*candidate.unresolved, *local.unresolved]})
            return candidate, "applied" if not candidate.unresolved and not candidate.clarify else "partial", "deepseek"
    if certain:
        return local, "applied", "local"
    if local.unresolved and not local.clarify:
        return local, "unresolved", "local"
    if answer and answer.status == "context" and not strict and not REQUEST_CUE.search(text):
        return DietIntent(), "context", "deepseek"
    if not answer and not strict and not local.clarify and not local.unresolved and not has_conditions(local):
        return DietIntent(), "context", "local"
    if answer and answer.status == "unresolved":
        issue = clause_issue(text, answer)
    else:
        issue = UnresolvedCondition(text=excerpt, reason="ambiguous", required=strict or answer is None)
    return DietIntent(unresolved=[issue]), "unresolved", "deepseek" if answer else "local"


def reconcile_request(clauses, answers, local, foods, recipes):
    result = DietIntent()
    coverage = []
    active_sources = set()
    for index, text in enumerate(clauses, 1):
        selected, status, source = decide_clause(text, answers.get(index), foods, recipes)
        # Treat the latest explicit taste or target as the current preference.
        result = combined_intent(selected, result)
        coverage.append({
            "text": text, "status": status, "source": source,
            "conditions": selected.model_dump(exclude_defaults=True, exclude={"clarify", "unresolved"}),
        })
        if status != "context":
            active_sources.add(source)

    # A verified exclusion list can continue after a comma. Retain that protection
    # without copying numeric requirements into a different meal scope.
    result_scopes = dict(each_scope(result))
    resolved_food_exclusions = {
        key for prefs in result_scopes.values() for name in prefs.exclude for key in foods.ids.get(name, ())
    }
    resolved_recipe_exclusions = {
        key for prefs in result_scopes.values() for name in prefs.exclude_dishes for key in recipes.ids.get(name, ())
    }
    for scope, prefs in each_scope(local):
        names = [name for name in prefs.exclude if foods.ids.get(name, set()) - resolved_food_exclusions]
        dishes = [name for name in prefs.exclude_dishes if recipes.ids.get(name, set()) - resolved_recipe_exclusions]
        if not (names or dishes):
            continue
        if scope not in result_scopes:
            result.meals[scope] = MealIntent(exclude=names, exclude_dishes=dishes)
        else:
            result_scopes[scope].exclude = list(dict.fromkeys(result_scopes[scope].exclude + names))
            result_scopes[scope].exclude_dishes = list(dict.fromkeys(result_scopes[scope].exclude_dishes + dishes))
    source = "deepseek_mixed" if active_sources == {"local", "deepseek"} else (
        "deepseek" if "deepseek" in active_sources else "local_fallback"
    )
    return result, source, coverage


def preference_group(foods, dishes, vocabulary, recipes):
    ingredient_ids = sorted({number for term in foods for number in vocabulary.ids.get(term, ())})
    dish_ids = sorted({number for term in dishes for number in recipes.ids.get(term, ())})
    return {"name": "或".join((*foods, *dishes)), "ids": ingredient_ids, "dish_ids": dish_ids}


def compile_preferences(prefs, vocabulary, recipes, unknown, notes, excluded=()):
    ids = set(excluded)
    for name in prefs.exclude:
        if name not in vocabulary.ids:
            unknown.append(name)
        ids.update(vocabulary.ids.get(name, ()))
    if prefs.no_spicy:
        ids.update(vocabulary.ids.get("辣椒", ()))

    dish_ids = set()
    for name in prefs.exclude_dishes:
        if name not in recipes.ids:
            unknown.append(f"菜库无法核对要排除的菜品或做法「{name}」")
        dish_ids.update(recipes.ids.get(name, ()))

    result = prefs.model_dump(include={"flavor", "diet", "nutrients", "nutrient_targets", "portion_size", *PREFERENCE_FLAGS})
    if prefs.soft_texture and prefs.light_oil and not prefs.flavor:
        result["flavor"] = "清淡"
    result.update(
        excluded_ids=sorted(ids), excluded_names=[vocabulary.names[key] for key in sorted(ids)],
        excluded_dish_ids=sorted(dish_ids), excluded_dishes=prefs.exclude_dishes,
    )
    for key in ("prefer", "avoid", "require"):
        food_terms = dict.fromkeys(getattr(prefs, key))
        recipe_terms = dict.fromkeys(getattr(prefs, key + "_dishes"))
        entries = [preference_group([name], [], vocabulary, recipes) for name in food_terms]
        entries += [preference_group([], [name], vocabulary, recipes) for name in recipe_terms]
        if key == "require":
            entries += [preference_group(group.foods, group.dishes, vocabulary, recipes) for group in prefs.require_any]
        available = []
        seen = set()
        for entry in entries:
            if entry["ids"] or entry["dish_ids"]:
                candidates = (tuple(entry["ids"]), tuple(entry["dish_ids"]))
                if candidates not in seen:
                    available.append(entry)
                    seen.add(candidates)
            elif key == "require":
                unknown.append(f"菜库没有可用的必选项「{entry['name']}」")
            else:
                notes.append(f"菜库暂时没有「{entry['name']}」对应的候选。")
        result[key] = available
    return result


CONDITION_REASONS = {
    "missing_data": "当前菜库缺少核对这项要求的数据",
    "unsupported_scope": "当前规划只覆盖一日三餐，每餐一道组合配方",
    "ambiguous": "需要你补充可用于筛选的具体条件",
}


def interpret(message, profile, ingredients, request, client=None, *, catalog=()):
    vocabulary = FoodVocabulary(ingredients)
    recipes = RecipeVocabulary(catalog)
    local = interpret_locally(message, vocabulary, recipes)
    parsed: DietIntent = local
    source = "local"
    coverage = []
    if MULTI_DAY.search(message):
        raise Invalid("当前规划器一次生成一日三餐。请选择其中一天要安排的餐食。")
    if client and message.strip():
        clauses = request_clauses(message)
        answers = client.parse(message, vocabulary, recipes, clauses) if clauses else None
        if not answers:
            source = "local_fallback"
        else:
            parsed, source, coverage = reconcile_request(clauses, answers, local, vocabulary, recipes)

    unknown = list(parsed.clarify)
    notes = []
    for condition in parsed.unresolved:
        detail = f"「{condition.text}」：" + CONDITION_REASONS[condition.reason]
        (unknown if condition.required else notes).append(detail)
    excluded = set(profile["excluded_ingredients"]) | set(request["exclude"])
    intent = compile_preferences(parsed, vocabulary, recipes, unknown, notes, excluded)
    intent["meals"] = {
        meal: compile_preferences(prefs, vocabulary, recipes, unknown, notes)
        for meal, prefs in parsed.meals.items()
    }
    if unknown:
        terms = "；".join(part[:140] for part in list(dict.fromkeys(unknown))[:5])
        message = f"这次还无法规划。请确认以下条件：{terms}。"
        if source == "local_fallback":
            message = "DeepSeek 暂未返回可用的解析结果。" + message
        elif source == "deepseek" and parsed.clarify:
            message = "DeepSeek 返回了需要确认的内容。" + message
        raise Invalid(message)

    diet = intent["diet"] or ("vegetarian" if request["vegetarian"] else None)
    return {
        **intent, "goal": parsed.goal or profile["goal"],
        "flavor": intent["flavor"] or profile["preferred_flavor"],
        "requested_flavor": parsed.flavor,
        "diet": diet, "vegetarian": diet in {"vegetarian", "vegan"},
        "balanced_energy": parsed.balanced_energy,
        "notes": list(dict.fromkeys(notes)),
        "interpreter": source,
        "interpretation_coverage": coverage,
    }


def summarized_names(names):
    head = "、".join(names[:8])
    return f"{head}等 {len(names)} 项" if len(names) > 8 else head


def explain(plan, intent, targets, recent):
    explanation = [f"每日能量以 {targets['energy_center']:g} kcal 为规划中心。"]
    if intent["notes"]:
        explanation.extend(intent["notes"])
    if intent["balanced_energy"]:
        explanation.append("本次按日常均衡三餐安排能量，并应用你的画像与明确提出的营养目标。")
    if intent["excluded_names"]:
        explanation.append(f"全天排除{summarized_names(intent['excluded_names'])}。")
    if intent["diet"]:
        description = {"vegetarian": "蛋奶素，排除肉类和海鲜", "vegan": "全素，排除肉类、海鲜、蛋和奶类"}
        explanation.append(f"全天采用{description[intent['diet']]}。")
    if intent["no_spicy"]:
        explanation.append("全天排除标记为微辣或含辣椒的菜。")
    if intent["excluded_dishes"]:
        explanation.append(f"全天排除菜品或做法「{summarized_names(intent['excluded_dishes'])}」。")
    preferred_targets = [
        label for key, label in (("high_protein", "高蛋白"), ("low_carb", "少碳水"), ("low_fat", "低脂"), ("light_oil", "少添加油"))
        if intent[key]
    ]
    if preferred_targets:
        explanation.append("全天偏好为" + "、".join(preferred_targets) + "。")

    soft_requested = [meal for meal in plan["meals"]
                      if intent["soft_texture"] or intent["meals"].get(meal["meal"], {}).get("soft_texture")]
    if soft_requested:
        matched_meals = "、".join(MEAL_NAMES[meal["meal"]] for meal in soft_requested if meal["soft_texture"])
        if matched_meals:
            explanation.append(f"{matched_meals}安排了菜库中标注为软口感的菜品。")
        remaining = "、".join(MEAL_NAMES[meal["meal"]] for meal in soft_requested if not meal["soft_texture"])
        if remaining:
            explanation.append(f"{remaining}未同时匹配软口感偏好和其他规划条件。")

    for meal in plan["meals"]:
        prefs = intent["meals"].get(meal["meal"], {})
        meal_name = MEAL_NAMES[meal["meal"]]
        if prefs.get("excluded_names"):
            explanation.append(f"{meal_name}排除{summarized_names(prefs['excluded_names'])}。")
        if prefs.get("excluded_dishes"):
            explanation.append(f"{meal_name}排除菜品或做法「{summarized_names(prefs['excluded_dishes'])}」。")
        for key, limits in prefs.get("nutrients", {}).items():
            label, unit = LABELS[key]
            shown = []
            if limits["min"] is not None:
                shown.append(f"至少 {limits['min']:g}")
            if limits["max"] is not None:
                shown.append(f"最多 {limits['max']:g}")
            explanation.append(f"{meal_name}{label}满足要求（{'、'.join(shown)} {unit}）。")
        wanted_flavor = prefs.get("flavor") or intent["requested_flavor"]
        if wanted_flavor:
            flavor = meal["flavor"]
            if wanted_flavor == flavor:
                explanation.append(f"{meal_name}安排了{flavor}口味，符合这餐的口味偏好。")
            else:
                explanation.append(f"{meal_name}希望{wanted_flavor}，本次安排的是{flavor}。")

        size = prefs.get("portion_size")
        if size:
            preference = plan["size_preferences"][meal["meal"]]
            target = preference["target_kcal"]
            actual = meal["nutrients"]["kcal"]
            title = "少吃一点" if size == "smaller" else "多吃一点"
            target_description = f"{meal_name}「{title}」的分配目标约为 {target:g} kcal，实际安排 {actual:g} kcal（{meal['portions']:g} 份）。"
            if meets_energy_preference(size, actual, target):
                explanation.append(target_description + "符合这餐的能量偏好。")
            else:
                usual = preference["usual_kcal"]
                if actual != usual and meets_energy_preference(size, actual, usual):
                    direction = "低于" if size == "smaller" else "高于"
                    target_description += f"实际能量已{direction}常规分配的 {usual:g} kcal。"
                count = preference["candidate_dishes"]
                if count:
                    target_description += f"单看这餐，有 {count} 道菜存在达到偏好目标的份量。本次方案还考虑了全天营养和其他要求。"
                else:
                    target_description += "这餐通过硬性筛选的菜品与可选份量中，没有达到该偏好目标的候选。"
                explanation.append(target_description)
        elif intent["portion_size"] == "smaller" and meal["portions"] > 1:
            explanation.append(f"{meal_name}实际安排 {meal['portions']:g} 份，超过了小份偏好。")
        elif intent["portion_size"] == "larger" and meal["portions"] < 1.25:
            explanation.append(f"{meal_name}实际安排 {meal['portions']:g} 份，低于大份偏好。")
        meal_ids = {item["id"] for item in meal["ingredients"]}
        preferences = prefs.get("require", []) + prefs.get("prefer", [])
        matched = [group["name"] for group in preferences if matches_group(group, meal["dish_id"], meal_ids)]
        if matched:
            explanation.append(f"{meal_name}安排了你想要的{'、'.join(matched)}。")
        missed = [group["name"] for group in prefs.get("prefer", []) if not matches_group(group, meal["dish_id"], meal_ids)]
        if missed:
            explanation.append(f"{meal_name}的方案未包含偏好的{'、'.join(missed)}。")

    chosen_ids = {item["id"] for meal in plan["meals"] for item in meal["ingredients"]}
    chosen_dishes = {meal["dish_id"] for meal in plan["meals"]}
    liked, unselected = [], []
    for group in intent["prefer"]:
        selected = chosen_ids.intersection(group["ids"]) or chosen_dishes.intersection(group["dish_ids"])
        (liked if selected else unselected).append(group["name"])
    if liked:
        explanation.append(f"三餐包含偏好的{'、'.join(liked)}。")
    if unselected:
        explanation.append(f"本次方案未包含偏好的{'、'.join(unselected)}。")
    if recent:
        explanation.append(f"参与排序的近 7 天饮食记录共 {sum(recent.values())} 条，优先减少重复菜品。")
    if plan["deviations"]:
        misses = "、".join(item["label"] for item in plan["deviations"])
        explanation.append(f"这份近似方案的{misses}超出推荐区间，详情见上方营养指标。")
    return explanation


def generate_plan(store, user_id, request, today=None, *, client=None):
    today = today or date.today()
    profile = store.profile(user_id)
    ingredients = store.ingredients()
    if set(request["exclude"]) - {item["id"] for item in ingredients}:
        raise Invalid("包含未知食材，请从食材列表选择。")
    catalog = store.dishes()[0]
    intent = interpret(request["message"], profile, ingredients, request, client, catalog=catalog)
    targets = calculate_targets(profile, intent["goal"], intent["high_protein"],
                                low_carb=intent["low_carb"], low_fat=intent["low_fat"])
    apply_requested_ranges(targets, intent["nutrients"], intent["nutrient_targets"])
    recent = store.recent_dishes(user_id, (today - timedelta(days=6)).isoformat(), today.isoformat())
    plan = plan_meals(catalog, targets, intent, recent)
    review = review_plan(plan, intent, catalog)
    return {
        **plan, "request": request["message"], "intent": intent, "targets": targets,
        "review": review,
        "explanation": explain(plan, intent, targets, recent),
        "tools": ["interpret_request", "calculate_targets", "plan_meals", "review_plan"],
    }
