"""Reference ranges for the classroom planner, based on adult demo profiles."""

ACTIVITY_FACTORS = {"low": 1.2, "light": 1.375, "moderate": 1.55, "high": 1.725}
GOAL_ADJUSTMENT = {"maintain": 0, "lose": -200, "gain": 200}
LABELS = {"kcal": ("能量", "kcal"), "protein": ("蛋白质", "g"), "carbs": ("碳水", "g"), "fat": ("脂肪", "g")}


def calculate_targets(profile, goal=None, high_protein=False, *, low_carb=False, low_fat=False):
    requested_goal = goal or profile["goal"]
    goal = requested_goal
    # Do not generate a reduced-energy target for an underweight adult profile.
    if goal == "lose" and profile["weight_kg"] / (profile["height_cm"] / 100) ** 2 < 18.5:
        goal = "maintain"
    sex_constant = 5 if profile["sex"] == "male" else -161
    resting = 10 * profile["weight_kg"] + 6.25 * profile["height_cm"] - 5 * profile["age"] + sex_constant
    factor = ACTIVITY_FACTORS[profile["activity"]]
    energy = round(max(resting, resting * factor + GOAL_ADJUSTMENT[goal]))
    intervals = {
        "kcal": (energy * 0.92, energy * 1.08),
        "protein": (energy * (0.20 if high_protein else 0.10) / 4, energy * 0.35 / 4),
        "carbs": (energy * (0.35 if low_carb else 0.45) / 4, energy * (0.52 if low_carb else 0.65) / 4),
        "fat": (energy * (0.15 if low_fat else 0.20) / 9, energy * (0.28 if low_fat else 0.35) / 9),
    }
    return {
        "resting_energy": round(resting), "activity_factor": factor, "energy_center": energy, "goal": goal, "requested_goal": requested_goal,
        "ranges": {
            key: {"min": round(lo, 1), "max": round(hi, 1), "label": LABELS[key][0], "unit": LABELS[key][1]}
            for key, (lo, hi) in intervals.items()
        },
    }


def planning_targets(profile, intent):
    """Separate the day's requested objective from the persisted profile reference."""
    from .storage import Invalid

    profile_targets = calculate_targets(profile)
    targets = calculate_targets(profile, intent["goal"], intent["high_protein"],
                                low_carb=intent["low_carb"], low_fat=intent["low_fat"])
    targets["profile_energy_center"] = profile_targets["energy_center"]
    targets["goal_source"] = intent.get("goal_source", "profile")
    targets["portion_preference"] = intent.get("portion_size")
    kcal_request = intent["nutrients"].get("kcal") or intent["nutrient_targets"].get("kcal")
    if kcal_request:
        lo, hi = kcal_request["min"], kcal_request["max"]
        if hi is not None and hi < targets["resting_energy"]:
            raise Invalid("全天能量目标低于本系统按画像估算的静息能量，不适合作为完整日餐方案。请调整全天目标。")
        if lo is not None and lo > targets["ranges"]["kcal"]["max"] * 1.5:
            raise Invalid("全天能量目标明显超出当前画像的参考范围，请核对输入。")
    elif intent.get("portion_size") == "larger":
        # Use the upper part of the existing range, not an unrestricted increase.
        # Individual meal size requests are handled by meal_share_targets instead.
        targets["energy_center"] = round(targets["energy_center"] * 1.06)
    apply_requested_ranges(targets, intent["nutrients"], intent["nutrient_targets"])
    targets["energy_center"] = max(targets["resting_energy"], targets["energy_center"])
    targets["energy_goal_adjusted"] = targets["goal"] != targets["requested_goal"]
    return targets


def apply_requested_ranges(targets, requested, preferred=None):
    """Use daily numeric requests as hard bounds, and center defaults on the requested energy."""
    preferred = preferred or {}
    energy_request = requested.get("kcal") or preferred.get("kcal")
    if energy_request:
        lower, upper = energy_request["min"], energy_request["max"]
        center = targets["energy_center"]
        if lower is not None and upper is not None:
            center = (lower + upper) / 2
        elif lower is not None:
            center = max(center, lower)
        elif upper is not None:
            center = min(center, upper)
        scale = max(1, center) / targets["energy_center"]
        targets["energy_center"] = max(1, round(center, 1))
        for band in targets["ranges"].values():
            band["min"] = round(band["min"] * scale, 1)
            band["max"] = round(band["max"] * scale, 1)

    for key, limits in requested.items():
        lower, upper = limits["min"], limits["max"]
        band = targets["ranges"][key]
        if lower is not None:
            band["min"] = lower
            if upper is None and band["max"] < lower:
                band["max"] = round(lower * 1.2, 1)
        if upper is not None:
            band["max"] = upper
            if lower is None and band["min"] > upper:
                band["min"] = round(upper * 0.85, 1)
    targets["requested_ranges"] = requested
    targets["preferred_ranges"] = preferred
