"""Reference ranges for the classroom planner, based on adult demo profiles."""

ACTIVITY_FACTORS = {"low": 1.2, "light": 1.375, "moderate": 1.55, "high": 1.725}
GOAL_ADJUSTMENT = {"maintain": 0, "lose": -200, "gain": 200}
LABELS = {"kcal": ("能量", "kcal"), "protein": ("蛋白质", "g"), "carbs": ("碳水", "g"), "fat": ("脂肪", "g")}


def calculate_targets(profile, goal=None, high_protein=False, *, low_carb=False, low_fat=False):
    goal = goal or profile["goal"]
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
        "resting_energy": round(resting), "activity_factor": factor, "energy_center": energy, "goal": goal,
        "ranges": {
            key: {"min": round(lo, 1), "max": round(hi, 1), "label": LABELS[key][0], "unit": LABELS[key][1]}
            for key, (lo, hi) in intervals.items()
        },
    }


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
