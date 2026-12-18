"""Five simultaneous planning requests against the running foodgit server.

Default: use the demo account with five independently authenticated sessions.
The script intentionally creates five real plan records and can incur DeepSeek
API charges. It does not edit profiles, recipes, or dietary intake records.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import ExitStack
from getpass import getpass
import json
from statistics import mean, median
from threading import Barrier
from time import perf_counter, sleep

import httpx


SCENARIOS = [
    ("明早想喝粥，中午微辣，晚餐清淡一些", False, []),
    ("今天想吃些口感软和、温和一点的饭菜", False, []),
    ("早饭想吃面，中午想吃鸡肉，晚上想少吃一点", False, []),
    ("想吃些清爽的蔬菜和主食", True, ["番茄", "土豆", "小白菜"]),
    ("今天想换换口味，尽量不要重复最近吃过的菜，不吃辣", False, ["花生", "鸡蛋"]),
]


def output(obj):
    print(json.dumps(obj, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--username", default="demo")
    parser.add_argument("--ask-password", action="store_true")
    parser.add_argument("--allow-local", action="store_true",
                        help="Permit SQLite or no DeepSeek, for local smoke tests only")
    args = parser.parse_args()
    base = f"http://127.0.0.1:{args.port}/api"
    password = getpass("登录密码: ") if args.ask_password else "food-demo"
    gate = Barrier(5)

    with ExitStack() as stack:
        observer = stack.enter_context(httpx.Client(base_url=base, timeout=3, trust_env=False))
        health = observer.get("/health")
        health.raise_for_status()
        initial = health.json()
        output({"阶段": "测试前检查", "数据库": initial["sql_store"],
                "DeepSeek已配置": initial["deepseek_configured"],
                "规划任务": initial["planning_jobs"], "服务健康": initial["status"]})
        if not args.allow_local and (initial["sql_store"] != "mysql" or not initial["deepseek_configured"]):
            parser.exit(1, "当前服务未同时启用 MySQL 和 DeepSeek；请检查 .env 并重启后端。\n"
                           "仅做本地冒烟测试时可加 --allow-local。\n")

        clients = []
        for _ in range(5):
            client = stack.enter_context(httpx.Client(base_url=base, timeout=180, trust_env=False))
            response = client.post("/auth/login", json={"username": args.username, "password": password})
            response.raise_for_status()
            client.headers["Authorization"] = "Bearer " + response.json()["token"]
            clients.append(client)

        response = clients[0].get("/ingredients")
        response.raise_for_status()
        names = {item["name"]: item["id"] for item in response.json()}
        scenarios = [{"message": msg, "vegetarian": vegetarian, "exclude": [names[n] for n in excludes]}
                     for msg, vegetarian, excludes in SCENARIOS]

        def submit(index):
            c = clients[index]
            request = scenarios[index]
            row = {"模拟用户": index + 1, "需求": request["message"]}
            gate.wait(timeout=15)
            start = perf_counter()
            try:
                response = c.post("/plans", json=request)
                row["规划耗时秒"] = round(perf_counter() - start, 3)
                row["HTTP"] = response.status_code
                if response.status_code != 201:
                    row["错误"] = response.text[:350]
                    return row
                plan = response.json()
                intent = plan.get("intent", {})
                diagnostic = intent.get("semantic_diagnostics") or {}
                row["解析模式"] = intent.get("interpreter")
                row["DeepSeek状态"] = diagnostic.get("state")
                row["DeepSeek请求次数"] = diagnostic.get("attempts")
                row["模型HTTP"] = diagnostic.get("http_status")
                explanation = plan.get("explanation_diagnostics") or {}
                row["DeepSeek说明状态"] = explanation.get("state")
                row["DeepSeek说明请求次数"] = explanation.get("attempts", 0)
                row["DeepSeek总请求次数"] = (diagnostic.get("attempts") or 0) + (explanation.get("attempts") or 0)
                row["方案ID"] = plan["id"]
                meals = plan["meals"]
                used = {ingredient["id"] for meal in meals for ingredient in meal["ingredients"]}
                row["三餐"] = [meal["name"] for meal in meals]
                row["硬性条件通过"] = (
                    {meal["meal"] for meal in meals} == {"breakfast", "lunch", "dinner"}
                    and len(meals) == 3
                    and not (used & set(request["exclude"]))
                    and all(r["status"] == "met" for r in plan.get("review", []) if r["required"])
                )
                saved = c.get("/plans/" + plan["id"])
                row["已保存并可读取"] = saved.status_code == 200 and saved.json().get("id") == plan["id"]
                return row
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                row["规划耗时秒"] = row.get("规划耗时秒", round(perf_counter() - start, 3))
                row["错误"] = type(exc).__name__ + ": " + str(exc)[:200]
                return row

        print("五个登录会话已准备好，开始同时发送请求。", flush=True)
        start = perf_counter()
        peak_active = peak_waiting = 0
        with ThreadPoolExecutor(max_workers=5) as pool:
            futures = [pool.submit(submit, i) for i in range(5)]
            while True:
                # Observe service-side active and queued counts while requests run.
                try:
                    h = observer.get("/health")
                    if h.status_code == 200:
                        stats = h.json()["planning_jobs"]
                        peak_active = max(peak_active, stats["active"])
                        peak_waiting = max(peak_waiting, stats["waiting"])
                except (httpx.HTTPError, ValueError, KeyError):
                    pass
                _, pending = wait(futures, timeout=.2)
                if not pending:
                    break
            results = [future.result() for future in futures]
        elapsed = perf_counter() - start

        for item in results:
            output(item)
        success = [r for r in results if r.get("HTTP") == 201 and r.get("硬性条件通过")
                   and r.get("已保存并可读取") and not r.get("错误")]
        times = [r["规划耗时秒"] for r in success]
        distinct = len({r["方案ID"] for r in success})
        model_used = sum(r.get("解析模式") in {"deepseek", "deepseek_mixed"} and r.get("DeepSeek状态") == "ok"
                         for r in success)
        after = observer.get("/health")
        after.raise_for_status()
        immediate = after.json()
        # The durable document outbox intentionally retries asynchronously.
        # Wait briefly to verify drain; do not count this in planning latency.
        deadline = perf_counter() + 8
        while after.json().get("pending_documents") and perf_counter() < deadline:
            sleep(.25)
            after = observer.get("/health")
            after.raise_for_status()
        output({"阶段": "总计", "模拟用户数": 5, "业务成功": len(success),
                "失败": 5 - len(success), "成功率": f"{len(success) / 5:.0%}",
                "成功方案中使用DeepSeek": model_used, "独立方案数": distinct,
                "成功方案中DeepSeek说明通过校验": sum(r.get("DeepSeek说明状态") == "ok" for r in success),
                "成功方案DeepSeek总请求次数": sum(r.get("DeepSeek总请求次数", 0) for r in success),
                "全部完成耗时秒": round(elapsed, 3),
                "成功请求平均耗时秒": round(mean(times), 3) if times else None,
                "成功请求中位耗时秒": round(median(times), 3) if times else None,
                "成功请求最大耗时秒": max(times) if times else None,
                "观测到的峰值执行数": peak_active, "观测到的峰值排队数": peak_waiting,
                "请求完成瞬间待同步文档数": immediate.get("pending_documents"),
                "测试后待同步文档数": after.json().get("pending_documents"),
                "测试后服务健康": after.json()["status"],
                "测试后规划任务": after.json()["planning_jobs"]})
        # Only end the sessions created by this script, never the user's browser session.
        for c in clients:
            try:
                c.post("/auth/logout")
            except httpx.HTTPError:
                pass
        return 0 if len(success) == distinct == 5 and (args.allow_local or model_used == 5) else 1


if __name__ == "__main__":
    raise SystemExit(main())
