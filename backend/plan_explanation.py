"""Explain only verified plan facts; the model can arrange them, not alter them."""
from .planner import MEAL_NAMES, matches_group


def build_explanation(plan, intent, targets, review, legacy, message, client=None):
    global_lines = [line for line in legacy if
                    (line.startswith(("每日", "全天", "参与排序", "本次按", "这份近似"))
                     or line in intent["notes"])]
    partial = bool(plan.get("skipped_meals"))
    global_lines.append(f"{'已规划餐次合计' if partial else '全天实际安排'} {plan['totals']['kcal']:g} kcal。")
    facts, order, reviews = {}, {}, {}
    by_scope = {m["meal"]: m for m in plan["meals"]}
    for scope, name in MEAL_NAMES.items():
        if scope in plan.get("skipped_meals", []):
            key = f"{scope}_1"
            facts[key] = "根据你的明确要求，本餐暂不安排菜品。"
            order[scope] = [key]
            continue
        meal = by_scope[scope]
        evidence = plan["meal_evidence"][scope]
        lines = [f"安排{meal['name']}，口味为{meal['flavor']}，实际约 {meal['nutrients']['kcal']:g} kcal；"
                 f"本餐参考分配约 {evidence['target_kcal']:g} kcal。"]
        if meal.get("catalog_meal", scope) != scope:
            lines.append("本餐从其他餐次的真实配方补充候选，仍按本餐约束筛选。")
        ids = {item["id"] for item in meal["ingredients"]}
        prefs = intent["meals"].get(scope, {})
        for group in prefs.get("require", []) + prefs.get("prefer", []):
            if matches_group(group, meal["dish_id"], ids):
                lines.append(f"针对你指定的{name}需求，配方实际包含「{group['name']}」。")
        if prefs.get("flavor"):
            lines.append(f"你希望本餐{prefs['flavor']}，实际为{meal['flavor']}。")
        if size := plan["size_preferences"].get(scope):
            lines.append(f"本餐份量偏好的能量参考值约 {size['target_kcal']:g} kcal，"
                         f"实际安排 {meal['nutrients']['kcal']:g} kcal、食材合计约 {meal['grams']:g} g。")
        if prefs.get("soft_texture") or intent.get("soft_texture"):
            lines.append("菜库标注为软口感配方。" if meal["soft_texture"] else "本餐未命中菜库的软口感标记。")
        for group, stat in zip(intent.get("prefer", []) + intent.get("require", []),
                               evidence["global_food_candidates"]):
            food = group["name"]
            if matches_group(group, meal["dish_id"], ids):
                lines.append(f"本餐含{food}，落实未指定餐次的食材/菜品要求。")
            elif not stat["candidate_count"]:
                lines.append(f"本餐通过硬性筛选的候选中没有可用的{food}配方。")
            else:
                alt = stat.get("alternative", {})
                reasons = {
                    "more_explicit_misses": "会降低其他明确餐次要求的命中数",
                    "larger_nutrition_gap": "会扩大全天营养推荐区间的偏差",
                    "higher_combination_cost": "综合排序得分较差（考虑营养、餐次偏好及近期重复）",
                    "no_advantage": "综合排序没有更优",
                    "hard_conflict": "没有同时满足全天硬性条件的可直接替换方案",
                }
                if alt.get("reason") in reasons:
                    candidate = f"以「{alt['name']}」替换本餐" if alt.get("name") else f"改为含{food}的候选"
                    if alt.get("comparison") == "move":
                        source = MEAL_NAMES[alt["source_meal"]]
                        if alt.get("name"):
                            lines.append(f"若将{food}从{source}移至{name}，{'保持其他已规划餐次不变' if partial else '保持第三餐不变'}，可比较{name}「{alt['name']}」"
                                         f"与{source}「{alt['source_replacement']}」的最佳可行替换组合；"
                                         f"该组合{reasons[alt['reason']]}，所以本次保留{source}的安排。")
                        else:
                            lines.append(f"若将{food}从{source}移至{name}并{'保持其他已规划餐次不变' if partial else '保持第三餐不变'}，"
                                         f"在当前候选中没有同时满足硬性条件的替换组合。")
                    else:
                        lines.append(f"{'保持其他已规划餐次不变' if partial else '保持另外两餐不变'}时，{candidate}{reasons[alt['reason']]}；因此本次没有在此餐安排{food}。")
        if meal["recent_count"]:
            lines.append(f"此菜近 7 天记录过 {meal['recent_count']} 次。")
        order[scope] = []
        for i, line in enumerate(lines):
            key = f"{scope}_{i+1}"
            facts[key] = line
            order[scope].append(key)
    statuses = {"met": "已满足", "unmet": "未满足", "ranked": "仅参与排序"}
    for i, row in enumerate(review, 1):
        reviews[f"r{i}"] = f"{row['scope']}：{row['rule']} — {statuses[row['status']]}" + (
            f"（{row['actual']}）" if row.get("actual") else "") + "。"
    counts = {status: sum(row["status"] == status for row in review) for status in statuses}
    coverage = (f"已核对 {len(review)} 项条件：满足 {counts['met']} 项、未满足 {counts['unmet']} 项、"
                f"仅参与排序 {counts['ranked']} 项。") if review else "未提出额外的可核对条件，按画像规划。"
    if intent["notes"]:
        coverage += " 未能精确解析或无法验证的内容见上方全局说明，不计为已满足。"
    diag = {"state": "not_configured" if client is None else "not_needed", "attempts": 0}
    review_order = list(reviews)
    if client is not None and message.strip():
        payload = {"request": message, "meals": plan["meals"], "totals": plan["totals"],
                   "targets": targets, "global": global_lines, "scope_facts": order,
                   "facts": facts, "verified_review": reviews}
        answer, diag = client.explain_plan(payload)
        # A full permutation is required, so even a valid model response cannot
        # hide an unmet preference or append a fabricated claim.
        if answer is not None:
            def permutation(value, keys):
                return isinstance(value, list) and all(isinstance(k, str) for k in value) and (
                    len(value) == len(keys) and set(value) == set(keys))
            if (isinstance(answer, dict) and set(answer) == {"meals", "review_order"}
                    and isinstance(answer["meals"], dict) and set(answer["meals"]) == set(order)
                    and all(permutation(answer["meals"][m], keys) for m, keys in order.items())
                    and permutation(answer["review_order"], review_order)):
                order = {m: answer["meals"][m] for m in MEAL_NAMES}
                review_order = answer["review_order"]
            else:
                diag = {**diag, "state": "invalid_output"}
    return {"global": global_lines, "meals": [
                {"meal": m, "lines": [facts[key] for key in keys]} for m, keys in order.items()],
            "coverage": coverage, "review": [reviews[key] for key in review_order]}, diag
