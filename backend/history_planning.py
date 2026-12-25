"""Use confirmed recent actual records to moderate conflicting soft objectives.

Recorded deviations do not create calorie debt or credit. Do not compensate
by lowering ordinary energy targets or by forcing extra intake. Keep explicit
meal/ingredient requirements and hard numeric bounds intact; tell the user
when a hard daily energy condition conflicts with the regular reference.
"""
from copy import deepcopy
from .nutrition import calculate_targets, planning_targets
from .storage import Invalid


def history_adjusted_targets(profile, intent, stats):
    alerts = {a["code"]: a for a in stats.get("insights", {}).get("alerts", []) if a["days"] >= 2}
    energy_alert = alerts.get("kcal_high") or alerts.get("kcal_low")
    effective = deepcopy(intent)
    changes, descriptions, causes = [], [], []

    def defer(key, description, alert):
        changes.append(key)
        descriptions.append(description)
        if alert not in causes:
            causes.append(alert)

    if energy_alert:
        high = energy_alert["code"] == "kcal_high"
        ordinary = calculate_targets(profile, "maintain")
        profile_reference = calculate_targets(profile)
        # High: never lower below ordinary just to compensate for past intake.
        # Honor an already established higher profile reference.
        # Low: avoid an additional discretionary decrease below maintenance.
        reference = (profile_reference if high and profile_reference["energy_center"] >= ordinary["energy_center"]
                     else ordinary)
        bound = reference["ranges"]["kcal"]
        hard = intent.get("nutrients", {}).get("kcal")
        if hard:
            # Never silently erase an explicit hard numeric constraint.
            if high and hard["min"] is not None and hard["min"] > bound["max"]:
                raise Invalid(f"近期连续 {energy_alert['days']} 天记录能量高于参考上限，本次明确的全天能量下限又高于常规参考区间。请核对记录并调整能量条件，再生成方案。")
            if not high and hard["max"] is not None and hard["max"] < bound["min"]:
                raise Invalid(f"近期连续 {energy_alert['days']} 天记录能量低于参考下限，本次明确的全天能量上限又低于常规参考区间。请核对记录并调整能量条件，再生成方案。")

        soft = effective.get("nutrient_targets", {}).get("kcal")
        if soft and not hard:
            lo, hi = soft["min"], soft["max"]
            soft_conflict = (lo is not None and lo > reference["energy_center"] if high else
                             hi is not None and hi < reference["energy_center"])
            if lo is not None and hi is not None:
                mid = (lo + hi) / 2
                soft_conflict = mid > reference["energy_center"] if high else mid < reference["energy_center"]
            if soft_conflict:
                effective["nutrient_targets"].pop("kcal", None)
                defer("numeric_preference", "额外提高能量的参考目标" if high else "额外降低能量的参考目标", energy_alert)

        goal_target = calculate_targets(profile, effective["goal"])["energy_center"]
        if (high and goal_target > reference["energy_center"]) or (not high and goal_target < reference["energy_center"]):
            effective["goal"] = reference["goal"]
            defer("goal", "额外提高能量的目标" if high else "降低能量的目标", energy_alert)

        if high and effective.get("portion_size") == "larger" and not hard:
            center = calculate_targets(profile, effective["goal"])["energy_center"]
            if round(center * 1.06) > reference["energy_center"]:
                effective["portion_size"] = None
                defer("portion", "全天多吃一点的偏好", energy_alert)
        elif not high and effective.get("portion_size") == "smaller":
            effective["portion_size"] = None
            defer("portion", "全天少吃一点的偏好", energy_alert)

    # A matching repeated macro finding can defer only an ordinary soft
    # composition preference in the same direction, not hard nutrition bounds.
    for code, flag, description in (
        ("protein_high", "high_protein", "额外提高蛋白质的偏好"),
        ("carbs_low", "low_carb", "减少碳水的偏好"),
        ("fat_low", "low_fat", "减少脂肪的偏好"),
    ):
        if code in alerts and effective.get(flag):
            effective[flag] = False
            defer(flag, description, alerts[code])

    targets = planning_targets(profile, effective)
    if not changes:
        return intent, targets, None

    effective["goal_source"] = "recent_intake"
    targets["goal_source"] = "recent_intake"
    original_center = None
    try:
        original_center = planning_targets(profile, intent)["energy_center"]
    except Invalid:
        # An out-of-reference discretionary numerical preference was replaced;
        # do not display it as a usable energy recommendation.
        pass

    primary = causes[0]
    estimated = any(day.get("assessment", {}).get("estimated", 0)
                    for day in stats.get("days", [])
                    if any(a["start"] <= day["date"] <= a["end"] for a in causes))
    prior = "、".join(descriptions)
    reason = f"近期连续 {primary['days']} 天的实际记录显示{primary['label']}" + ("（含参考估算）" if estimated else "") + "。"
    if len(causes) > 1:
        reason += "同时存在其他持续的营养偏离。"
    summary = f"为避免继续向同一方向偏离，本次暂不采用{prior}；其他明确的营养、食材、口味及餐次要求仍参与规划。"
    adjustment = {
        "direction": "low" if primary["code"].endswith("_low") else "high",
        "days": primary["days"], "start": primary["start"], "end": primary["end"],
        "causes": [{"code": a["code"], "label": a["label"], "days": a["days"],
                    "start": a["start"], "end": a["end"]} for a in causes],
        "estimated": estimated, "changes": changes,
        "requested_energy_center": original_center, "applied_energy_center": targets["energy_center"],
        "requested_goal": intent["goal"], "applied_goal": effective["goal"],
        "requested_portion": intent.get("portion_size"), "applied_portion": effective.get("portion_size"),
        "reason": reason, "summary": summary, "deferred_preference": prior,
    }
    return effective, targets, adjustment
