"""Assess recorded intake against the current profile, never against unexecuted plans."""
from collections import defaultdict
from datetime import date, timedelta
import re

from .nutrition import LABELS, calculate_targets
from .storage import MEALS, NUTRIENTS

SPICY = re.compile(r"微辣|麻辣|香辣|重辣|特辣|爆辣|超辣|酸辣|辣椒|辣子|辣味|火辣|剁椒|辣炒")
NOT_SPICY = re.compile(r"不辣|无辣|免辣|不放辣|不加辣|不含辣|去辣|无.*辣椒")


def spicy_meals(rows):
    result = defaultdict(set)
    for row in rows:
        name = row["dish_name"]
        if NOT_SPICY.search(name):
            continue
        if SPICY.search(name) or row.get("flavor") == "微辣":
            result[row["eaten_on"]].add(row["meal"])
    return result


def issue(code, label, detail, guidance):
    return {"code": code, "label": label, "detail": detail, "guidance": guidance}


def assess_day(day, targets, spicy):
    meals = day["meals"]
    complete = all(meals[m]["entries"] for m in MEALS)
    unknown = {key for key in NUTRIENTS if any(m["unknown"].get(key, 0) for m in meals.values())}
    issues = []
    if complete:
        for key in NUTRIENTS:
            if key in unknown:
                continue
            bounds = targets["ranges"][key]
            current = day["total"][key]
            high = current > bounds["max"]
            if not high and current >= bounds["min"]:
                continue
            label, unit = LABELS[key]
            direction = "高于" if high else "低于"
            bound = bounds["max"] if high else bounds["min"]
            if key == "kcal":
                guidance = (
                    "长期摄入超过身体所需可能造成体重变化；核对记录和份量，保持规律均衡进餐，不必通过跳餐补偿。"
                    if high else
                    "持续能量摄入不足可能出现疲劳、乏力等情况；先核对是否漏记，保持规律进餐和充足、多样的饮食。"
                )
            else:
                guidance = "持续偏离参考范围时，可关注各类食物的搭配和来源；参考实际需要，保持均衡饮食。"
            issues.append(issue(f"{key}_{'high' if high else 'low'}", f"{label}偏{'高' if high else '低'}",
                                f"已记录 {current:g} {unit}，{direction}参考{'上限' if high else '下限'} {bound:g} {unit}。",
                                guidance))
    if len(spicy) >= 2:
        names = dict(zip(MEALS, ("早餐", "午餐", "晚餐")))
        issues.append(issue("spicy_frequency", "多餐偏辣",
                            "、".join(names[m] for m in MEALS if m in spicy) + "记录有偏辣菜品。",
                            "辣度与个人耐受情况不能仅由菜名判断。若有胃部不适、反流等情况，可留意与口味的关系，搭配不同口味。"))
    skipped = [m for m in MEALS if meals[m]["skipped"]]
    if skipped:
        issues.append(issue("skipped_meal", "有未就餐记录",
                            f"当天有 {len(skipped)} 餐明确登记为未进食。",
                            "留意实际就餐规律和全天营养是否充足；若持续食欲下降或不适，可咨询专业人士。"))
    status = "attention" if issues else ("balanced" if complete and not unknown else "incomplete")
    return {"status": status, "complete": complete, "unknown": sorted(unknown),
            "estimated": sum(m.get("estimated", 0) for m in meals.values()),
            "issues": issues, "spicy_meals": len(spicy)}


def analyze_intake(grid, profile, pattern_rows, *, today=None):
    today = today or date.today()
    targets = calculate_targets(profile)
    spicy = spicy_meals(pattern_rows)
    for day in grid:
        day["assessment"] = assess_day(day, targets, spicy[day["date"]])
    # Today may be ongoing. Positive evidence (such as two spicy meals)
    # counts immediately; a still-unknown metric uses yesterday as its end.
    # Never bridge a missing historical day.
    alerts = []
    if grid:
        latest = grid[-1]
        current = latest["assessment"]
        codes = {finding["code"]: (finding, grid) for finding in current["issues"]}
        if len(grid) > 1 and latest["date"] == today.isoformat():
            for finding in grid[-2]["assessment"]["issues"]:
                code = finding["code"]
                metric = code.split("_")[0]
                not_yet_assessed = not current["complete"] or (
                    metric in NUTRIENTS and metric in current["unknown"])
                if code not in codes and not_yet_assessed:
                    codes[code] = (finding, grid[:-1])
        for code, (finding, recent) in codes.items():
            streak = []
            for day in reversed(recent):
                match = next((i for i in day["assessment"]["issues"] if i["code"] == code), None)
                if not match or (streak and date.fromisoformat(streak[-1]) - date.fromisoformat(day["date"]) != timedelta(days=1)):
                    break
                streak.append(day["date"])
            if len(streak) >= 2:
                alerts.append({**finding, "days": len(streak), "start": streak[-1], "end": streak[0]})
    return {"reference": targets["ranges"], "alerts": alerts}


def dashboard_stats(store, user_id, end, days, *, profile=None, today=None):
    start = end - timedelta(days=days - 1)
    rows = store.daily_meals(user_id, start.isoformat(), end.isoformat())
    index = {(row["eaten_on"], row["meal"]): row for row in rows}
    grid = []
    for step in range(days):
        day = (start + timedelta(days=step)).isoformat()
        meals = {}
        for meal in MEALS:
            row = index.get((day, meal), {})
            meals[meal] = {"entries": row.get("entries", 0), **{n: round(row.get(n, 0), 1) for n in NUTRIENTS},
                           "unknown": row.get("unknown", {n: 0 for n in NUTRIENTS}),
                           "skipped": row.get("skipped", False), "estimated": row.get("estimated", 0)}
        grid.append({
            "date": day, "meals": meals,
            "total": {n: round(sum(meal[n] for meal in meals.values()), 1) for n in NUTRIENTS},
        })
    insights = analyze_intake(grid, profile if profile is not None else store.profile(user_id),
                              store.intake_patterns(user_id, start.isoformat(), end.isoformat()), today=today)
    return {
        "insights": insights, "days": grid, "recorded_days": len({row["eaten_on"] for row in rows}),
        "records": sum(row["entries"] for row in rows),
        "estimated_records": sum(row.get("estimated", 0) for row in rows),
        "totals": {key: round(sum(row[key] for row in rows), 1) for key in NUTRIENTS},
        "unknown": {key: sum(row.get("unknown", {}).get(key, 0) for row in rows) for key in NUTRIENTS},
    }

