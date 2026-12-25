"""Coordinate intent interpretation, nutrition targets, planning and explanations."""
from datetime import date, timedelta
import re

from .intents import (
    DietIntent, FoodVocabulary, MEAL_MARKERS, MealIntent, NO_ALLERGY, NutrientRequest, PREFERENCE_FLAGS, SELECTOR_FIELDS,
    clause_context, SemanticChoice, DAY_SCOPE,
    UnresolvedCondition, interpret_locally, strip_lead_in, apply_food_or_recipe,
)
from .nutrition import LABELS
from .intake_insights import dashboard_stats
from .history_planning import history_adjusted_targets
from .dish_search import eligible, meal_scope
from .plan_review import review_plan
from .plan_explanation import build_explanation
from .planner import MEAL_NAMES, matches_group, meets_energy_preference, plan_meals
from .recipe_tags import RecipeVocabulary
from .request_contract import has_conditions, request_clauses
from .storage import Invalid


from .semantic_policy import (
    ACTION_CUE, REQUEST_CUE, CLINICAL_CUE, MILD, OIL, TEXTURE, literal_hard_request, ordinary_preference, culinary_attributes,
)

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
        "skip_meal": local.skip_meal or remote.skip_meal,
        "diet": "vegan" if "vegan" in {local.diet, remote.diet} else local.diet or remote.diet,
        "portion_size": local.portion_size or remote.portion_size,
        "nutrients": nutrients,
        "nutrient_targets": {**remote.nutrient_targets, **local.nutrient_targets},
        "require_any": local.require_any + [choice for choice in remote.require_any if choice not in local.require_any],
        "semantic_preferences": local.semantic_preferences + [
            choice for choice in remote.semantic_preferences if choice not in local.semantic_preferences
        ],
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


def each_scope(intent):
    yield "day", intent
    yield from intent.meals.items()


def hard_facts(intent, *, scoped, foods, recipes):
    facts = set()
    for scope, prefs in each_scope(intent):
        location = scope if scoped else ""
        for key in ("no_spicy", "diet", "skip_meal"):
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


def positive_food_facts(intent, foods, recipes):
    # Recognized literal preferences are scope-sensitive, just like hard facts.
    return {(scope, key, tuple(sorted(vocabulary.ids[term])))
            for scope, prefs in each_scope(intent)
            for key, vocabulary in (("prefer", foods), ("prefer_dishes", recipes))
            for term in getattr(prefs, key) if vocabulary.ids.get(term)}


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
        text=excerpt, reason=answer.reason,
        required=literal_hard_request(evidence) or (answer.required and not ordinary_preference(evidence)
            and not re.search(r"尽量|最好|优先|如果可以", evidence)),
    )


def safe_model_preferences(candidate, text, recipes, scope_hint=None):
    """Normalize open-ended suggestions without turning them into strict requirements."""
    ordinary = ordinary_preference(text)
    result = candidate.model_copy(deep=True)
    if ordinary and not DAY_SCOPE.search(text):
        from .intents import MEAL_WORDS
        explicit_meals = {MEAL_WORDS[m.group()] for m in MEAL_MARKERS.finditer(text)}
        target = next(iter(explicit_meals)) if len(explicit_meals) == 1 else (scope_hint if not explicit_meals else None)
        if target:
            # Explicit meal context overrides a model's accidental global soft preferences.
            target_prefs = result.meals.setdefault(target, MealIntent())
            for field in ("flavor", "portion_size"):
                if getattr(result, field) and not getattr(target_prefs, field):
                    setattr(target_prefs, field, getattr(result, field))
                setattr(result, field, None)
            for field in ("prefer", "prefer_dishes", "avoid", "avoid_dishes", "semantic_preferences"):
                target_prefs_value = getattr(target_prefs, field)
                setattr(target_prefs, field, target_prefs_value + getattr(result, field))
                setattr(result, field, [])
            for flag in PREFERENCE_FLAGS:
                if flag != "no_spicy":
                    setattr(target_prefs, flag, getattr(target_prefs, flag) or getattr(result, flag))
                    setattr(result, flag, False)
            # Other explicitly unrelated meals must not acquire inferred soft choices.
            for meal in list(result.meals):
                if meal != target:
                    wrong = result.meals[meal]
                    if wrong.semantic_preferences:
                        target_prefs.semantic_preferences.extend(wrong.semantic_preferences)
                    del result.meals[meal]
    for scope, prefs in each_scope(result):
        # Attach the user's words, not model-generated medical assertions, to each rank list.
        groups = []
        for group in prefs.semantic_preferences:
            ids = list(dict.fromkeys(key for key in group.dish_ids if key in recipes.by_id
                                     and (scope == "day" or recipes.by_id[key]["meal"] == scope)))
            if ids:
                groups.append(SemanticChoice(label=text[:48], dish_ids=ids))
        prefs.semantic_preferences = groups
        if ordinary and not re.search(r"素食|吃素|全素|纯素|蛋奶素|动物性|忌口|不辣|无辣|不吃辣", text):
            # Unstated absolute bans/mandatory items cannot be inferred from feelings.
            # Demote food choices to ranking preferences, and leave nutrition to the profile.
            if prefs.no_spicy:
                prefs.flavor = prefs.flavor or "清淡"
            prefs.no_spicy = False
            prefs.diet = None
            for hard, soft in (("require", "prefer"), ("require_dishes", "prefer_dishes"),
                               ("exclude", "avoid"), ("exclude_dishes", "avoid_dishes")):
                setattr(prefs, soft, list(dict.fromkeys(getattr(prefs, soft) + getattr(prefs, hard))))
                setattr(prefs, hard, [])
            for choice in prefs.require_any:
                prefs.prefer = list(dict.fromkeys(prefs.prefer + choice.foods))
                prefs.prefer_dishes = list(dict.fromkeys(prefs.prefer_dishes + choice.dishes))
            prefs.require_any = []
            # Do not create calorie/macro restrictions or targets from vague goals.
            if not re.search(r"\d|[零一二两三四五六七八九十百千万]+\s*(?:千卡|大卡|克)", text):
                prefs.nutrients = {}
                prefs.nutrient_targets = {}
        if ordinary and scope == "day" and not re.search(r"体重|减脂|增肌|增重|减重|减肥|瘦身|保持身材", text):
            result.goal = None
    return result


def offline_semantics(text, scope_hint, recipes):
    """Approximate common sensory/meal-experience preferences from actual recipe attributes."""
    attrs, balanced = culinary_attributes(text)
    if not attrs and not balanced:
        return None
    local = DietIntent(balanced_energy=balanced)
    scope = scope_hint
    markers = list(MEAL_MARKERS.finditer(text))
    if markers:
        from .intents import MEAL_WORDS
        scope = MEAL_WORDS[markers[-1].group()]
    prefs = local.meals.setdefault(scope, MealIntent()) if scope else local
    for key, value in attrs.items():
        setattr(prefs, key, value)
    if any(attrs.get(key) for key in ("soft_texture", "flavor", "light_oil")):
        ranked = {}
        for key, dish in recipes.by_id.items():
            if scope and dish["meal"] != scope:
                continue
            score = 0.0
            if attrs.get("soft_texture"):
                score += 3 * (key in recipes.tags["软口感"])
                score += 0.5 * (key in recipes.tags["粥类"])
            if attrs.get("flavor"):
                score += 1.5 * (dish.get("flavor") == attrs["flavor"])
            oil = sum(item["grams"] for item in dish.get("ingredients", ()) if item["category"] == "oil")
            if attrs.get("light_oil"):
                score += max(0, 1 - oil / 20)
            if score > 0:
                ranked.setdefault(dish["meal"], []).append((-score, key))
        ids = [key for candidates in ranked.values() for _, key in sorted(candidates)[:5]]
        if ids:
            prefs.semantic_preferences = [SemanticChoice(label=text[:48], dish_ids=ids)]
    return local


def decide_clause(text, answer, foods, recipes, scope_hint=None):
    """Use semantic candidates for ordinary wishes; never weaken actual safety constraints."""
    local_text = (MEAL_NAMES[scope_hint] + text) if scope_hint else text
    local = interpret_locally(local_text, foods, recipes)
    certain = local_is_grounded(local, foods, recipes)
    strict = literal_hard_request(text)
    ordinary = ordinary_preference(text)
    excerpt = text[:140]
    if NO_ALLERGY.fullmatch(strip_lead_in(text)):
        return DietIntent(), "context", "local"
    if MULTI_DAY.search(text) or CLINICAL_CUE.search(text):
        issue = UnresolvedCondition(text=excerpt, reason="unsupported_scope", required=True)
        return DietIntent(unresolved=[issue]), "unresolved", "local"
    if any(issue.required for issue in local.unresolved):
        return local, "unresolved", "local"
    if strict and any(
            name not in foods.ids for _, prefs in each_scope(local) for name in prefs.exclude):
        return local, "unresolved", "local"
    if certain and strict and (answer is None or answer.status != "applied"):
        return local, "applied", "local"
    if answer and answer.intent is not None and answer.status != "context":
        candidate = safe_model_preferences(answer.intent, text, recipes, scope_hint)
        candidate.skip_meal = False
        for scope, prefs in candidate.meals.items():
            prefs.skip_meal = bool(local.meals.get(scope) and local.meals[scope].skip_meal)
        scoped = True  # An unqualified literal restriction is also scope-sensitive (whole day).
        local_facts = hard_facts(local, scoped=scoped, foods=foods, recipes=recipes)
        candidate_facts = hard_facts(candidate, scoped=scoped, foods=foods, recipes=recipes)
        if certain and local_facts != candidate_facts:
            return local, "applied", "local"
        # The LLM may recognize the ingredient but put it in only one meal or
        # turn a direct meal request into a whole-day suggestion. Keep exact
        # recognized food choices and their explicit scopes in that case.
        literal_foods = positive_food_facts(local, foods, recipes)
        if certain and literal_foods and literal_foods != positive_food_facts(candidate, foods, recipes):
            return local, "applied", "local"
        # A compound statement can contain a locally verified mandatory item and
        # an unfamiliar, ordinary wish. Do not discard the verified hard fact
        # merely because the model decided to return only a ranking signal.
        if (local_facts and local.clarify and
                all(not literal_hard_request(part) and not CLINICAL_CUE.search(part) for part in local.clarify)
                and all(all(name in foods.ids for name in prefs.exclude + prefs.require)
                        and all(name in recipes.ids for name in prefs.exclude_dishes + prefs.require_dishes)
                        for _, prefs in each_scope(local))
                and any(prefs.semantic_preferences for _, prefs in each_scope(candidate))):
            ranking = DietIntent(meals={meal: MealIntent(semantic_preferences=prefs.semantic_preferences)
                                        for meal, prefs in candidate.meals.items() if prefs.semantic_preferences},
                                 semantic_preferences=candidate.semantic_preferences)
            local.clarify = []
            return combined_intent(local, ranking), "applied", "deepseek_mixed"
        if ordinary:
            for _, prefs in each_scope(candidate):
                for field, vocabulary in (("prefer", foods), ("avoid", foods),
                                          ("prefer_dishes", recipes), ("avoid_dishes", recipes)):
                    setattr(prefs, field, [term for term in getattr(prefs, field) if vocabulary.ids.get(term)])
        if has_conditions(candidate) and (not strict or candidate_facts or any(issue.required for issue in candidate.unresolved)):
            if answer.status == "unresolved":
                issue = clause_issue(text, answer, partial=True)
                candidate.unresolved.append(issue)
            elif local.unresolved:
                candidate.unresolved.extend(issue for issue in local.unresolved if issue not in candidate.unresolved)
            if candidate.clarify and ordinary:
                candidate.unresolved.append(UnresolvedCondition(text=excerpt, reason="ambiguous", required=False))
                candidate.clarify = []
            if ordinary:
                # A model can't make an everyday preference blocking merely by setting required=true.
                candidate.unresolved = [issue.model_copy(update={"required": False})
                                        for issue in candidate.unresolved]
            if certain and candidate.clarify:
                return local, "applied", "local"
            return candidate, "applied" if not candidate.unresolved and not candidate.clarify else "partial", "deepseek"
    if certain:
        return local, "applied", "local"
    if local.unresolved and not local.clarify:
        return local, "unresolved", "local"
    if answer and answer.status == "context" and not strict and not ACTION_CUE.search(text):
        return DietIntent(), "context", "deepseek"
    if not answer and not strict and not local.clarify and not local.unresolved and not has_conditions(local):
        return DietIntent(), "context", "local"
    if ordinary:
        # A safe culinary approximation is better than asking the user for a calorie number.
        # If no proxy applies, report that gap and still honour the other plan/profile constraints.
        guess = offline_semantics(text, scope_hint, recipes)
        local.clarify = []
        for _, prefs in each_scope(local):
            prefs.exclude = [name for name in prefs.exclude if name in foods.ids]
            prefs.exclude_dishes = [name for name in prefs.exclude_dishes if name in recipes.ids]
        if guess:
            return combined_intent(guess, local), "inferred", "local"
        if answer and answer.status == "unresolved":
            issue = clause_issue(text, answer)
        else:
            issue = UnresolvedCondition(text=excerpt, reason="ambiguous", required=False)
        local.unresolved.append(issue.model_copy(update={"required": False}))
        return local, "partial" if has_conditions(local) else "unresolved", "local"
    if not strict and not answer and not CLINICAL_CUE.search(text):
        # A background statement with no identifiable requirement should not stop other clauses.
        # A clear mandatory statement was already detected above; unknown hard items stay blocked.
        return DietIntent(unresolved=[UnresolvedCondition(text=excerpt, reason="ambiguous", required=False)]), "unresolved", "local"
    if answer and answer.status == "unresolved":
        issue = clause_issue(text, answer)
    else:
        issue = UnresolvedCondition(text=excerpt, reason="ambiguous", required=strict or answer is None)
    return DietIntent(unresolved=[issue]), "unresolved", "deepseek" if answer else "local"


def reconcile_request(clauses, answers, local, foods, recipes):
    result = DietIntent()
    coverage = []
    active_sources = set()
    active_meal = None
    exclusion_scope = None
    for index, text in enumerate(clauses, 1):
        scope_hint, active_meal = clause_context(text, active_meal)
        continued = MealIntent()
        literal_list = re.sub(r"^(?:还有|以及|和|跟|及|与)\s*", "", text.strip())
        if (exclusion_scope is not None and not MEAL_MARKERS.search(text) and not DAY_SCOPE.search(text)
                and apply_food_or_recipe(continued, "exclude", literal_list, foods, recipes)):
            # "不吃葱，姜，蒜" is one exclusion list, never independent positive wishes.
            selected = DietIntent(**continued.model_dump()) if exclusion_scope == "day" else DietIntent(meals={exclusion_scope: continued})
            status, source = "applied", "local"
            active_meal = None if exclusion_scope == "day" else exclusion_scope
        else:
            selected, status, source = decide_clause(text, answers.get(index), foods, recipes, scope_hint)
            # A short, otherwise unrecognized item immediately following a literal
            # exclusion may be an unlisted ingredient ("不吃葱，紫苏"). Do not turn
            # it into harmless context or tell the user that the restriction met.
            if (exclusion_scope is not None and re.fullmatch(r"[\u3400-\u9fff]{1,6}", literal_list)
                    and not REQUEST_CUE.search(text) and not MEAL_MARKERS.search(text)
                    and not re.match(r"我|他|她|今天|明天|后天|最近|现在|因为|谢谢|感觉|好吧|可以|没事", literal_list)
                    and interpret_locally(literal_list, foods, recipes).clarify
                    and not any(prefs.exclude or prefs.exclude_dishes for _, prefs in each_scope(selected))):
                selected = DietIntent(unresolved=[UnresolvedCondition(
                    text=literal_list[:140], reason="missing_data", required=True)])
                status, source = "unresolved", "local"
        scopes_with_exclusions = [scope for scope, prefs in each_scope(selected)
                                  if prefs.exclude or prefs.exclude_dishes]
        exclusion_scope = scopes_with_exclusions[0] if len(scopes_with_exclusions) == 1 else None
        # Treat the latest explicit taste or target as the current preference.
        result = combined_intent(selected, result)
        coverage.append({
            "text": text, "status": status, "source": source,
            "conditions": selected.model_dump(exclude_defaults=True, exclude={"clarify", "unresolved"}),
        })
        if status != "context":
            active_sources.update(("local", "deepseek") if source == "deepseek_mixed" else (source,))

    # A verified exclusion list can continue after a comma. Retain that protection
    # without copying numeric requirements into a different meal scope.
    result_scopes = dict(each_scope(result))
    for scope, prefs in each_scope(local):
        # Compare the same scope only. A breakfast-only exclusion cannot stand in
        # for a day-wide exclusion, or for the same exclusion at dinner.
        existing = result_scopes.get(scope, MealIntent())
        global_prefs = result if scope != "day" else MealIntent()
        resolved_food_exclusions = {key for name in existing.exclude + global_prefs.exclude for key in foods.ids.get(name, ())}
        resolved_recipe_exclusions = {key for name in existing.exclude_dishes + global_prefs.exclude_dishes for key in recipes.ids.get(name, ())}
        names = [name for name in prefs.exclude if foods.ids.get(name, set()) - resolved_food_exclusions]
        dishes = [name for name in prefs.exclude_dishes if recipes.ids.get(name, set()) - resolved_recipe_exclusions]
        if not (names or dishes):
            continue
        if scope not in result_scopes:
            result.meals[scope] = MealIntent(exclude=names, exclude_dishes=dishes)
        else:
            result_scopes[scope].exclude = list(dict.fromkeys(result_scopes[scope].exclude + names))
            result_scopes[scope].exclude_dishes = list(dict.fromkeys(result_scopes[scope].exclude_dishes + dishes))
    # An explicit unknown allergen is not made safe by a model choosing different
    # dishes. Full-message parsing may see it even if an individual clause misses it.
    for _, prefs in each_scope(local):
        for name in prefs.exclude:
            if name in foods.ids or any(name in p.exclude for _, p in each_scope(result)):
                continue
            if any(name in text and (literal_hard_request(text) or
                (idx > 0 and text.strip() == name and literal_hard_request(clauses[idx - 1])))
                   for idx, text in enumerate(clauses)):
                result.unresolved.append(UnresolvedCondition(text=name[:140], reason="missing_data", required=True))
    source = "deepseek_mixed" if active_sources == {"local", "deepseek"} else (
        "deepseek" if "deepseek" in active_sources else "local_fallback"
    )
    return result, source, coverage


def preference_group(foods, dishes, vocabulary, recipes):
    ingredient_ids = sorted({number for term in foods for number in vocabulary.ids.get(term, ())})
    dish_ids = sorted({number for term in dishes for number in recipes.ids.get(term, ())})
    return {"name": "或".join((*foods, *dishes)), "ids": ingredient_ids, "dish_ids": dish_ids}


def compile_preferences(prefs, vocabulary, recipes, unknown, notes, excluded=(), scope="day"):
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

    result = prefs.model_dump(include={"flavor", "diet", "nutrients", "nutrient_targets", "portion_size", "skip_meal", *PREFERENCE_FLAGS})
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
    result["semantic_preferences"] = []
    for group in prefs.semantic_preferences:
        ids = list(dict.fromkeys(key for key in group.dish_ids if key in recipes.by_id and
                                 (scope == "day" or recipes.by_id[key]["meal"] == scope)))
        if ids:
            result["semantic_preferences"].append({
                "label": group.label, "dish_ids": ids,
                "candidate_meals": sorted({recipes.by_id[key]["meal"] for key in ids}),
            })
        else:
            notes.append(f"「{group.label}」没有可验证的语义候选菜品。")
    return result


CONDITION_REASONS = {
    "missing_data": "当前菜库缺少核对这项要求的数据",
    "unsupported_scope": "超出当前日常一日三餐规划范围（不提供疾病食谱或临床营养方案）",
    "ambiguous": "需要你补充可用于筛选的具体条件",
}


def add_search_preferences(parsed, clauses, catalog, search):
    """Resolve broad positive wishes to ranked recipes. Leave all constraints intact."""
    active = None
    matched = set()
    for text in clauses:
        inherited, active = clause_context(text, active)
        scope = meal_scope(text, inherited)
        culinary = ordinary_preference(text) or any(cue.search(text) for cue in (MILD, OIL, TEXTURE))
        if (not eligible(text) or not culinary or len(matched) >= 6
                or re.search(r"\d|热量|千卡|增肌|减脂|均衡|换换|不重复", text)
                or any(d["name"] in text for d in catalog)):
            continue
        prefs = parsed.meals.get(scope) if scope else parsed
        if prefs and (prefs.skip_meal or prefs.require or prefs.require_dishes or prefs.prefer or prefs.prefer_dishes):
            continue
        hits = search.search(catalog, text, scope, limit=10)
        if not hits:
            continue
        if prefs is None:
            prefs = parsed.meals.setdefault(scope, MealIntent())
        existing = [g for g in prefs.semantic_preferences if g.label != text[:48]]
        if len(existing) >= 8:
            continue
        prefs.semantic_preferences = existing + [SemanticChoice(label=text[:48], dish_ids=[d["id"] for d in hits])]
        matched.add(text)
    if matched:
        parsed.unresolved = [issue for issue in parsed.unresolved
                             if issue.required or issue.reason != "ambiguous" or issue.text not in matched]
    return matched


def interpret(message, profile, ingredients, request, client=None, *, catalog=(), dish_search=None):
    vocabulary = FoodVocabulary(ingredients)
    recipes = RecipeVocabulary(catalog)
    local = interpret_locally(message, vocabulary, recipes)
    parsed: DietIntent = local
    source = "local"
    coverage = []
    if MULTI_DAY.search(message):
        raise Invalid("当前规划器一次生成一日三餐。请选择其中一天要安排的餐食。")
    if CLINICAL_CUE.search(message):
        raise Invalid("当前系统仅提供普通日常餐食规划，不能制定疾病、医嘱或特殊医疗营养方案。")
    diagnostic = {"state": "not_configured" if client is None else "not_needed", "attempts": 0}
    if message.strip():
        clauses = request_clauses(message)
        outcome = client.parse(message, vocabulary, recipes, clauses) if client and clauses else None
        if outcome is not None:
            diagnostic = {"state": outcome.state, "attempts": outcome.attempts,
                          "http_status": outcome.http_status, "repair": outcome.repair,
                          "valid_clauses": len(outcome.answers)}
        answers = outcome.answers if outcome else {}
        if answers:
            parsed, source, coverage = reconcile_request(clauses, answers, local, vocabulary, recipes)
        elif local.clarify or any(name not in vocabulary.ids for _, prefs in each_scope(local) for name in prefs.exclude):
            # Exact rule parsing retains established hard facts; broad preferences
            # are handled per clause without blocking the whole plan.
            parsed, _, coverage = reconcile_request(clauses, {}, local, vocabulary, recipes)
            source = "local_fallback" if client else "local"
        elif client:
            source = "local_fallback"
        retrieved = add_search_preferences(parsed, clauses, catalog, dish_search) if dish_search else set()
        if retrieved:
            diagnostic["dish_retrieval"] = "chromadb"
            for row in coverage:
                if row["text"] in retrieved:
                    row["retrieval"] = "chromadb"
                    if row["status"] == "unresolved" and not any(c.text == row["text"] for c in parsed.unresolved):
                        row["status"] = "inferred"

    # Deterministically recognized goals and portion preferences survive missing
    # or conflicting model fields. Preserve the scope of individual meal requests.
    parsed.goal = local.goal or parsed.goal
    parsed.portion_size = local.portion_size or parsed.portion_size
    for meal, prefs in local.meals.items():
        if prefs.portion_size:
            parsed.meals.setdefault(meal, MealIntent()).portion_size = prefs.portion_size
        if prefs.skip_meal:
            parsed.meals.setdefault(meal, MealIntent()).skip_meal = True
    parsed.skip_meal = False
    unknown = list(parsed.clarify)
    notes = []
    for condition in parsed.unresolved:
        reason = CONDITION_REASONS[condition.reason]
        if not condition.required and condition.reason == "ambiguous":
            reason = "未能精确匹配这项普通偏好，已根据其余条件及画像生成方案"
        detail = f"「{condition.text}」：" + reason
        (unknown if condition.required else notes).append(detail)
    for row in coverage:
        if row["status"] == "inferred":
            notes.append(f"「{row['text']}」按可验证的口感、口味等日常偏好近似理解（不是医学判断）。")
    excluded = set(profile["excluded_ingredients"]) | set(request["exclude"])
    intent = compile_preferences(parsed, vocabulary, recipes, unknown, notes, excluded)
    intent["meals"] = {
        meal: compile_preferences(prefs, vocabulary, recipes, unknown, notes, scope=meal)
        for meal, prefs in parsed.meals.items()
    }
    registered_ingredient_ids = {i["id"] for dish in catalog for i in dish["ingredients"]}
    unused_exclusions = {key for prefs in (intent, *intent["meals"].values())
                         for key in prefs["excluded_ids"] if key not in registered_ingredient_ids}
    if unused_exclusions:
        notes.append("当前菜库配方未登记：" + "、".join(vocabulary.names[key] for key in sorted(unused_exclusions))
                     + "。已保留排除条件；核对仅针对菜库登记的配方。")
    # Explicit meal-local food desires are optimized individually, not as a daily union.
    for meal, prefs in intent["meals"].items():
        prefs["explicit_food_preferences"] = prefs["prefer"]
    if unknown:
        terms = "；".join(part[:140] for part in list(dict.fromkeys(unknown))[:5])
        message = f"这次还无法规划。请确认以下条件：{terms}。"
        raise Invalid(message)

    diet = intent["diet"] or ("vegetarian" if request["vegetarian"] else None)
    return {
        **intent, "goal": parsed.goal or profile["goal"],
        "goal_source": "request" if parsed.goal else "profile",
        "flavor": intent["flavor"] or profile["preferred_flavor"],
        "requested_flavor": parsed.flavor,
        "diet": diet, "vegetarian": diet in {"vegetarian", "vegan"},
        "balanced_energy": parsed.balanced_energy,
        "notes": list(dict.fromkeys(notes)),
        "interpreter": source,
        "prompt_version": getattr(client, "prompt_version", None) if message.strip() else None,
        "interpretation_coverage": coverage,
        "semantic_diagnostics": diagnostic,
    }


def summarized_names(names):
    head = "、".join(names[:8])
    return f"{head}等 {len(names)} 项" if len(names) > 8 else head


def explain(plan, intent, targets, recent):
    explanation = [f"每日能量以 {targets['energy_center']:g} kcal 为规划中心。"]
    if intent["notes"]:
        explanation.extend(intent["notes"])
    if intent.get("semantic_preferences") or any(prefs.get("semantic_preferences") for prefs in intent["meals"].values()):
        explanation.append("已将含蓄表达转换为真实菜品的语义候选，作为软偏好参与组合排序；实际命中情况见下方搭配说明。")
    if plan.get("skipped_meals"):
        names = "、".join(MEAL_NAMES[m] for m in plan["skipped_meals"])
        explanation.append(f"本次按你的要求不安排{names}，仅规划其余餐次；未安排不代表建议不进食。全天参考目标不变，不强制把未安排餐次的能量转移到其他餐。")
    elif intent["balanced_energy"]:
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
        if meal.get("catalog_meal", meal["meal"]) != meal["meal"]:
            explanation.append(f"{meal_name}的原餐次候选不能充分满足规划条件，已从其他餐次选用符合条件的真实配方。")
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
            target_description = f"{meal_name}「{title}」的分配目标约为 {target:g} kcal，实际安排 {actual:g} kcal（食材合计约 {meal['grams']:g} g）。"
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
            explanation.append(f"{meal_name}实际食材用量约 {meal['grams']:g} g，未达到小份偏好。")
        elif intent["portion_size"] == "larger" and meal["portions"] < 1.25:
            explanation.append(f"{meal_name}实际食材用量约 {meal['grams']:g} g，未达到大份偏好。")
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
        explanation.append(f"全天方案至少一餐包含偏好的{'、'.join(liked)}。")
    if unselected:
        explanation.append(f"本次方案未包含偏好的{'、'.join(unselected)}。")
    if recent:
        explanation.append(f"参与排序的近 7 天饮食记录共 {sum(recent.values())} 条，优先减少重复菜品。")
    if plan["deviations"] and not plan.get("skipped_meals"):
        misses = "、".join(item["label"] for item in plan["deviations"])
        explanation.append(f"这份近似方案的{misses}超出推荐区间，详情见上方营养指标。")
    return explanation


def generate_plan(store, user_id, request, today=None, *, client=None, dish_search=None):
    today = today or date.today()
    profile = store.profile(user_id)
    ingredients = store.ingredients()
    if set(request["exclude"]) - {item["id"] for item in ingredients}:
        raise Invalid("包含未知食材，请从食材列表选择。")
    catalog = store.dishes()[0]
    intent = interpret(request["message"], profile, ingredients, request, client, catalog=catalog, dish_search=dish_search)
    stats = dashboard_stats(store, user_id, today, 7, profile=profile, today=today)
    effective, targets, adjustment = history_adjusted_targets(profile, intent, stats)
    recent = store.recent_dishes(user_id, (today - timedelta(days=6)).isoformat(), today.isoformat())
    plan = plan_meals(catalog, targets, effective, recent)
    review = review_plan(plan, effective, catalog)
    if adjustment:
        review.append({"scope": "全天", "rule": adjustment["deferred_preference"],
                       "status": "unmet", "required": False,
                       "actual": "结合近期饮食记录，已调整为本次规划目标"})
    explanation = explain(plan, effective, targets, recent)
    detail, diagnostics = build_explanation(plan, effective, targets, review, explanation, request["message"], client)
    return {
        **plan, "request": request["message"], "intent": intent, "targets": targets,
        **({"history_adjustment": adjustment, "effective_intent": effective} if adjustment else {}),
        "review": review,
        "explanation": explanation, "explanation_detail": detail, "explanation_diagnostics": diagnostics,
        "tools": ["interpret_request", *(["search_dishes"] if intent["semantic_diagnostics"].get("dish_retrieval") else []),
                  "review_recent_intake", "calculate_targets", "plan_meals", "review_plan", "explain_plan"],
    }


def replace_plan_meal(store, user_id, original, meal, today=None):
    """Re-optimize only the selected meal using the saved, already parsed request."""
    from copy import deepcopy

    today = today or date.today()
    old = next((m for m in original.get("meals", []) if m["meal"] == meal), None)
    if old is None:
        raise Invalid("该餐原本未安排菜品，若需安排请重新生成整份方案。")
    if not original.get("intent") or not original.get("targets") or "meals" not in original["intent"]:
        raise Invalid("旧方案缺少重新优化所需信息，请重新生成。")
    intent = deepcopy(original["intent"])
    effective = deepcopy(original.get("effective_intent", intent))
    targets = deepcopy(original["targets"])
    # Still honor newly saved ingredient exclusions; never bypass them when
    # reusing an older plan's parsed preferences and nutrition targets.
    excluded = set(store.profile(user_id)["excluded_ingredients"])
    names = {i["id"]: i["name"] for i in store.ingredients()}
    for prefs in (intent, effective):
        prefs["excluded_ids"] = sorted(set(prefs["excluded_ids"]) | excluded)
        prefs["excluded_names"] = [names[i] for i in prefs["excluded_ids"] if i in names]
    catalog = store.dishes()[0]
    recent = store.recent_dishes(user_id, (today - timedelta(days=6)).isoformat(), today.isoformat())
    fixed = {m["meal"]: m for m in original["meals"] if m["meal"] != meal}
    plan = plan_meals(catalog, targets, effective, recent, fixed=fixed, replacing=(meal, old["dish_id"]))
    review = review_plan(plan, effective, catalog)
    adjustment = original.get("history_adjustment")
    if adjustment:
        review.append({"scope": "全天", "rule": adjustment["deferred_preference"],
                       "status": "unmet", "required": False,
                       "actual": "保留原方案已根据近期记录调整后的目标"})
    explanation = explain(plan, effective, targets, recent)
    explanation.insert(0, f"仅更换{MEAL_NAMES[meal]}，其余已安排餐次的菜品和用量保持不变，并按原规划目标重新核对全天营养。")
    # No second LLM request is needed: the saved structured intent is sufficient.
    detail, diagnostics = build_explanation(plan, effective, targets, review, explanation, original["request"])
    detail["global"].insert(0, explanation[0])
    return {**plan, "request": original["request"], "intent": intent, "targets": targets,
            "effective_intent": effective, "replacement": {"from_plan_id": original["id"], "meal": meal,
                "previous_dish_id": old["dish_id"], "previous_name": old["name"],
                "locked_meals": [m for m in MEAL_NAMES if m != meal]},
            **({"history_adjustment": adjustment} if adjustment else {}),
            "review": review, "explanation": explanation, "explanation_detail": detail,
            "explanation_diagnostics": diagnostics,
            "tools": ["reuse_saved_intent", "lock_other_meals", "plan_meals", "review_plan", "explain_plan"]}
