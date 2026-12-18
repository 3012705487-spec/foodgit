"""Exercise a running local instance with real API calls and print semantic diagnostics.

Requires the user to opt in: these requests may spend API balance and save plans
to the selected test account/database. No API password/key is printed.
"""
import argparse
import getpass
import json
from time import perf_counter

import httpx


DEFAULT_CASES = [
    "想吃点对肠胃温和的",
    "中午想来点像小时候在家里吃的那种踏实的味道",
    "忙了一整天，晚饭想吃点清爽但不油腻的",
    "今天想换个口味，早餐想吃软和一点的",
    "想吃点舒服的，同时不吃花生",
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--username", default="demo")
    parser.add_argument("--prompt", action="append", help="输入自定义需求，可以多次指定")
    parser.add_argument("--confirm", action="store_true", help="同意调用实际 API 并新增测试规划")
    args = parser.parse_args()
    if not args.confirm:
        parser.error("请确认这会消耗 API 余额并保存测试规划，然后使用 --confirm。")
    base = f"http://127.0.0.1:{args.port}/api"
    with httpx.Client(base_url=base, timeout=120, trust_env=False) as client:
        health = client.get("/health")
        health.raise_for_status()
        status = health.json()
        print(json.dumps({"sql_store": status.get("sql_store"),
                          "deepseek_configured": status.get("deepseek_configured"),
                          "intent_prompt_version": status.get("intent_prompt_version")}, ensure_ascii=False))
        if status.get("intent_prompt_version") != "semantic-grounded-v3" or not status.get("deepseek_configured"):
            raise SystemExit("没有检测到已配置密钥的新版 Agent，请检查 .env 和启动目录。")
        password = getpass.getpass("测试账号密码（默认演示账号 food-demo）：") or "food-demo"
        login = client.post("/auth/login", json={"username": args.username, "password": password})
        login.raise_for_status()
        token = login.json()["token"]
        client.headers["Authorization"] = "Bearer " + token
        for text in args.prompt or DEFAULT_CASES:
            start = perf_counter()
            try:
                res = client.post("/plans", json={"message": text})
                elapsed = round(perf_counter() - start, 2)
                data = res.json()
                output = {"request": text, "http": res.status_code, "seconds": elapsed}
                if res.status_code == 201:
                    intent = data["intent"]
                    output.update({
                        "interpreter": intent["interpreter"], "model": intent.get("semantic_diagnostics"),
                        "meals": [m["name"] for m in data["meals"]],
                        "semantic_matches": [r for r in data["review"] if r["rule"].startswith("语义候选")],
                        "coverage": intent.get("interpretation_coverage"),
                        "notes": intent.get("notes", []),
                    })
                else:
                    output["detail"] = data.get("detail")
                print(json.dumps(output, ensure_ascii=False))
            except (httpx.HTTPError, ValueError):
                print(json.dumps({"request": text, "error": "连接失败或返回非 JSON"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
