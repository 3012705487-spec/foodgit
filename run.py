import argparse
import os

import uvicorn
from scripts.local_services import start_if_managed

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="食序 · 本地饮食规划原型")
    parser.add_argument("--port", default=8000, type=int)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--workers", default=1, type=int, help="后端进程数量（默认 1，Windows 也可使用）")
    parser.add_argument("--limit-concurrency", default=100, type=int, help="每进程 HTTP 并发保护上限")
    args = parser.parse_args()
    if not 1 <= args.workers <= 16 or args.limit_concurrency < 1:
        parser.error("workers 应为 1 至 16，limit-concurrency 必须为正整数")
    start_if_managed()
    # Embedded Chroma permits a single writer per persistent directory.
    if args.workers > 1:
        os.environ["FOOD_CHROMA_IN_MEMORY"] = "1"
    uvicorn.run("backend.api:create_app", factory=True, host=args.host, port=args.port,
                workers=args.workers, limit_concurrency=args.limit_concurrency)
