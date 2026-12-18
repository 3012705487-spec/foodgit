"""Local HTTP smoke/load test with a temporary SQLite database and no paid API calls."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

import httpx


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18766)
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--read-workers", type=int, default=10)
    parser.add_argument("--plans", type=int, default=16)
    args = parser.parse_args()
    if args.requests < 1 or args.read_workers < 1 or not 1 <= args.plans <= 100:
        parser.error("requests/read-workers must be positive; plans must be 1–100")
    with TemporaryDirectory(prefix="food-benchmark-") as directory:
        env = {**os.environ, "FOOD_SQL_BACKEND": "sqlite", "FOOD_MONGO_URI": "",
               "FOOD_DEEPSEEK_API_KEY": "", "FOOD_DATA_DIR": directory,
               "FOOD_PLAN_WORKERS": "2", "FOOD_PLAN_QUEUE_SIZE": "8", "FOOD_PLAN_QUEUE_TIMEOUT": "8",
               "NO_PROXY": "127.0.0.1,localhost"}
        # Fail if the port is in use. Never benchmark an existing user server by accident.
        import socket
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", args.port))
        log_path = Path(directory) / "server.log"
        with log_path.open("w+b") as log:
            process = subprocess.Popen([sys.executable, str(ROOT / "run.py"), "--port", str(args.port)],
                                       cwd=ROOT, env=env, stdout=log, stderr=log)
            try:
                base = f"http://127.0.0.1:{args.port}/api"
                with httpx.Client(base_url=base, timeout=30, trust_env=False) as client:
                    for _ in range(150):
                        if process.poll() is not None:
                            raise RuntimeError("临时测试服务启动失败。")
                        try:
                            response = client.get("/health")
                            if response.status_code == 200:
                                health = response.json()
                                if (health["sql_store"] != "sqlite" or health["deepseek_configured"]
                                        or health["planning_jobs"]["max_active"] != 2):
                                    raise RuntimeError("测试服务配置不匹配，已停止。")
                                break
                        except httpx.HTTPError:
                            pass
                        sleep(.1)
                    else:
                        raise RuntimeError("临时测试服务启动超时。")
                    subprocess.run([sys.executable, str(ROOT / "scripts/benchmark.py"), "--port", str(args.port),
                                    "--requests", str(args.requests), "--workers", str(args.read_workers)],
                                   cwd=ROOT, env=env, check=True)
                    token = client.post("/auth/login", json={"username": "demo", "password": "food-demo"}).json()["token"]
                    client.headers["Authorization"] = "Bearer " + token

                    def plan(_):
                        # Empty text: no LLM even if another config somehow enabled it.
                        try:
                            return client.post("/plans", json={"message": ""}).status_code
                        except httpx.HTTPError:
                            return "network_error"

                    start = perf_counter()
                    with ThreadPoolExecutor(max_workers=args.plans) as pool:
                        statuses = Counter(pool.map(plan, range(args.plans)))
                    print(json.dumps({"concurrent_plans": args.plans,
                                      "status_counts": {str(k): v for k, v in statuses.items()},
                                      "elapsed_s": round(perf_counter() - start, 2),
                                      "persisted_plans": client.get("/plans").json()["total"],
                                      "health": client.get("/health").json()["status"]}, ensure_ascii=False))
            finally:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                if process.returncode not in (0, -15, 1):
                    log.seek(0)
                    print(log.read().decode(errors="replace")[-2000:], file=sys.stderr)


if __name__ == "__main__":
    main()
