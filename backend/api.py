from contextlib import asynccontextmanager
import asyncio
from datetime import date, timedelta
from io import BytesIO
import os
from pathlib import Path as FilePath
import logging
import sqlite3
import re
from typing import Annotated, Literal
from uuid import uuid4

import pymysql

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps, UnidentifiedImageError
from starlette.concurrency import run_in_threadpool

from .agent import generate_plan
from .config import Settings
from .concurrency import PlanningJobs, ServiceBusy
from .documents import LocalDocuments, MongoDocuments
from .intent_client import DeepSeekIntentClient
from .intake_estimate import estimate_record
from .mysql import MySQLStore
from .models import (ActualRecord, DishInput, Login, Meal, NewUser, PlanRequest, Profile,
                     Record, ResetPassword, UserEnabled, UserRole)
from .nutrition import calculate_targets
from .plan_service import PlanService
from .storage import MEALS, NUTRIENTS, Invalid, Store


logger = logging.getLogger(__name__)

ROOT = FilePath(__file__).resolve().parents[1]
MAX_UPLOAD = 5 * 1024 * 1024
PAGE = Annotated[int, Query(ge=1, le=100_000)]
SIZE = Annotated[int, Query(ge=1, le=100)]
ID = Annotated[int, Path(gt=0, le=2_147_483_647)]


def paginated(items, total, page, size):
    return {"items": items, "total": total, "page": page, "size": size}


def dashboard_stats(store, user_id, end, days):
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
                           "skipped": row.get("skipped", False)}
        grid.append({
            "date": day, "meals": meals,
            "total": {n: round(sum(meal[n] for meal in meals.values()), 1) for n in NUTRIENTS},
        })
    return {
        "days": grid, "recorded_days": len({row["eaten_on"] for row in rows}),
        "records": sum(row["entries"] for row in rows),
        "estimated_records": sum(row.get("estimated", 0) for row in rows),
        "totals": {key: round(sum(row[key] for row in rows), 1) for key in NUTRIENTS},
        "unknown": {key: sum(row.get("unknown", {}).get(key, 0) for row in rows) for key in NUTRIENTS},
    }


def save_image(content, images, dish_id, store):
    try:
        with Image.open(BytesIO(content), formats=("JPEG", "PNG", "WEBP")) as source:
            if source.width * source.height > 16_000_000 or getattr(source, "is_animated", False):
                raise Invalid("请上传 1600 万像素以内的静态图片。")
            source = ImageOps.exif_transpose(source)
            source.thumbnail((720, 540))
            source = source.convert("RGBA")
            image = Image.new("RGB", source.size, "white")
            image.paste(source, mask=source.getchannel("A"))
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise Invalid("图片无法读取，请上传有效的 JPG、PNG 或 WebP。") from exc

    key = f"dish-{dish_id}.jpg"
    if not store.set_image(dish_id, key):
        raise HTTPException(404, "菜品不存在。")
    temp = images / f".{uuid4().hex}.tmp"
    try:
        image.save(temp, "JPEG", quality=85, optimize=True)
        temp.replace(images / key)
    finally:
        temp.unlink(missing_ok=True)
    return {"image_url": f"/images/{key}"}


def create_app(data_dir=None, settings=None):
    settings = settings or Settings.load()
    data_dir = FilePath(data_dir or os.environ.get("FOOD_DATA_DIR", ROOT / "runtime"))
    images = data_dir / "images"
    # Store objects are scoped to the FastAPI instance; opened resources are cleaned up in lifespan.
    store = None

    async def sync_documents(service, stop):
        while not stop.is_set():
            await run_in_threadpool(service.flush)
            try:
                await asyncio.wait_for(stop.wait(), timeout=5)
            except asyncio.TimeoutError:
                pass

    @asynccontextmanager
    async def lifespan(app):
        nonlocal store
        images.mkdir(parents=True, exist_ok=True)
        store = MySQLStore(settings) if settings.sql_backend == "mysql" else Store(data_dir / "food.sqlite3")
        docs = intent_client = jobs = worker = None
        stop = asyncio.Event()
        try:
            await run_in_threadpool(store.initialize)
            if settings.mongo_uri:
                docs = await run_in_threadpool(MongoDocuments, settings.mongo_uri, settings.mongo_database)
            else:
                docs = LocalDocuments(data_dir / "agent_runs")
            if settings.deepseek_api_key:
                intent_client = DeepSeekIntentClient(settings.deepseek_api_key, max_connections=settings.plan_workers)
            jobs = PlanningJobs(settings.plan_workers, settings.plan_queue_size, settings.plan_queue_timeout)
            service = PlanService(store, docs)
            app.state.store = store
            app.state.documents = docs
            app.state.plan_service = service
            app.state.intent_client = intent_client
            app.state.plan_jobs = jobs
            worker = asyncio.create_task(sync_documents(service, stop))
            yield
        finally:
            # Drain synchronous planning work before closing network/database resources.
            if jobs is not None:
                await jobs.close()
            stop.set()
            if worker is not None:
                await worker
            if intent_client is not None:
                await run_in_threadpool(intent_client.close)
            if docs is not None:
                await run_in_threadpool(docs.close)
            if isinstance(store, MySQLStore):
                await run_in_threadpool(store.close)

    app = FastAPI(title="食序 · 饮食规划 API", version="0.5.0", lifespan=lifespan)
    bearer = HTTPBearer(auto_error=False)

    def session(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        token = credentials.credentials if credentials else ""
        user = store.user(token) if 30 < len(token) < 80 else None
        if not user:
            raise HTTPException(401, "请先登录。", headers={"WWW-Authenticate": "Bearer"})
        return user, token

    def authenticated(active=Depends(session)):
        return active[0]

    def member(user=Depends(authenticated)):
        if user["role"] != "member":
            raise HTTPException(403, "此功能仅普通用户可以使用。")
        return user

    def catalog_reader(user=Depends(authenticated)):
        if user["role"] not in ("member", "dish_admin"):
            raise HTTPException(403, "仅普通用户和菜品管理员可以查看菜品库。")
        return user

    def dish_admin(user=Depends(authenticated)):
        if user["role"] != "dish_admin":
            raise HTTPException(403, "此功能仅菜品管理员可以使用。")
        return user

    def user_admin(user=Depends(authenticated)):
        if user["role"] != "user_admin":
            raise HTTPException(403, "此功能仅用户管理员可以使用。")
        return user

    @app.exception_handler(ServiceBusy)
    async def on_busy(_request, exc):
        return JSONResponse(status_code=503, content={"detail": str(exc)}, headers={"Retry-After": "3"})

    @app.exception_handler(pymysql.OperationalError)
    async def on_mysql_error(_request, exc):
        logger.warning("MySQL operation failed (code=%s).", exc.args[0] if exc.args else "unknown")
        return JSONResponse(status_code=503, content={"detail": "数据库暂时不可用，请稍后重试。"},
                            headers={"Retry-After": "3"})

    @app.exception_handler(sqlite3.OperationalError)
    async def on_sqlite_error(_request, exc):
        if (getattr(exc, "sqlite_errorcode", 0) & 0xff) in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
            return JSONResponse(status_code=503, content={"detail": "数据库繁忙，请稍后重试。"},
                                headers={"Retry-After": "3"})
        logger.warning("SQLite operation failed (code=%s).", getattr(exc, "sqlite_errorcode", "unknown"))
        return JSONResponse(status_code=500, content={"detail": "数据库操作失败。"})

    @app.exception_handler(Invalid)
    async def on_invalid(_request, exc):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(RequestValidationError)
    async def on_validation(_request, exc):
        errors = [{key: item[key] for key in ("loc", "msg", "type")} for item in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors})

    @app.get("/api/health")
    def health():
        databases = {}
        for name, database in (("relational", store), ("documents", app.state.documents)):
            try:
                database.ping()
                databases[name] = "ok"
            except Exception:
                databases[name] = "unavailable"
        pending = None
        if databases["relational"] == "ok":
            try:
                pending = store.pending_count()
            except Exception:
                databases["relational"] = "unavailable"
        return {
            "status": "ok" if all(value == "ok" for value in databases.values()) and pending == 0 else "degraded",
            "sql_store": store.kind, "plan_store": store.kind, "document_store": app.state.documents.kind,
            "deepseek_configured": app.state.intent_client is not None,
            "intent_prompt_version": getattr(app.state.intent_client, "prompt_version", None),
            "planning_jobs": app.state.plan_jobs.stats(),
            "databases": databases, "pending_documents": pending, "date": date.today().isoformat(),
        }

    @app.post("/api/auth/login")
    def login(payload: Login):
        token = store.login(payload.username, payload.password)
        user = store.user(token) if token else None
        if not user:
            raise HTTPException(401, "账号或密码不正确。")
        return {"token": token, "user": user}

    @app.post("/api/auth/register", status_code=201)
    def register(payload: NewUser):
        return {"id": store.create_user(payload.model_dump())}

    @app.post("/api/auth/logout", status_code=204)
    def logout(active=Depends(session)):
        store.logout(active[1])

    @app.get("/api/me")
    def me(user=Depends(authenticated)):
        return user

    @app.get("/api/profile")
    def profile(user=Depends(member)):
        return store.profile(user["id"])

    @app.put("/api/profile")
    def update_profile(payload: Profile, user=Depends(member)):
        store.save_profile(user["id"], payload.model_dump())
        return store.profile(user["id"])

    @app.get("/api/targets")
    def targets(user=Depends(member)):
        return calculate_targets(store.profile(user["id"]))

    @app.get("/api/ingredients")
    def ingredients(_user=Depends(catalog_reader)):
        return store.ingredients()

    @app.get("/api/dishes")
    def dishes(_user=Depends(catalog_reader), meal: Meal | None = None, q: str = Query("", max_length=48),
               page: PAGE = 1, size: SIZE = 8):
        rows, total = store.dishes(meal, q.strip(), page, size)
        return paginated(rows, total, page, size)

    @app.post("/api/dishes", status_code=201)
    def add_dish(payload: DishInput, _admin=Depends(dish_admin)):
        return {"id": store.create_dish(payload.model_dump())}

    @app.put("/api/dishes/{dish_id}")
    def edit_dish(dish_id: ID, payload: DishInput, _admin=Depends(dish_admin)):
        if not store.update_dish(dish_id, payload.model_dump()):
            raise HTTPException(404, "菜品不存在。")
        return {"id": dish_id}

    @app.get("/api/users")
    def users(_admin=Depends(user_admin), q: str = Query("", max_length=48), page: PAGE = 1, size: SIZE = 20):
        rows, total = store.users(q.strip(), page, size)
        return paginated(rows, total, page, size)

    @app.post("/api/users", status_code=201)
    def add_user(payload: NewUser, _admin=Depends(user_admin)):
        return {"id": store.create_user(payload.model_dump())}

    @app.put("/api/users/{user_id}/role", status_code=204)
    def change_role(user_id: ID, payload: UserRole, actor=Depends(user_admin)):
        if not store.set_user_role(actor["id"], user_id, payload.role):
            raise HTTPException(404, "用户不存在。")

    @app.put("/api/users/{user_id}/enabled", status_code=204)
    def enable_user(user_id: ID, payload: UserEnabled, actor=Depends(user_admin)):
        if not store.set_user_enabled(actor["id"], user_id, payload.enabled):
            raise HTTPException(404, "用户不存在。")

    @app.put("/api/users/{user_id}/password", status_code=204)
    def reset_password(user_id: ID, payload: ResetPassword, actor=Depends(user_admin)):
        if not store.reset_user_password(actor["id"], user_id, payload.password):
            raise HTTPException(404, "用户不存在。")

    @app.put("/api/dishes/{dish_id}/image")
    async def upload_image(dish_id: ID, request: Request, _admin=Depends(dish_admin)):
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_UPLOAD:
                raise HTTPException(413, "图片不能超过 5 MB。")
            data.extend(chunk)
        return await run_in_threadpool(save_image, data, images, dish_id, store)

    @app.post("/api/plans", status_code=201)
    async def create_plan(payload: PlanRequest, user=Depends(member)):
        def execute():
            result = generate_plan(store, user["id"], payload.model_dump(), client=app.state.intent_client)
            return app.state.plan_service.save(user["id"], result)

        return await app.state.plan_jobs.run(execute)

    @app.get("/api/plans")
    def plans(user=Depends(member), page: PAGE = 1, size: SIZE = 8):
        rows, total = store.plans(user["id"], (page - 1) * size, size)
        return paginated(rows, total, page, size)

    @app.get("/api/plans/{plan_id}")
    def plan(plan_id: str, user=Depends(member)):
        if not re.fullmatch("[0-9a-f]{32}", plan_id):
            raise HTTPException(404, "方案不存在。")
        doc = store.plan(user["id"], plan_id)
        if not doc:
            raise HTTPException(404, "方案不存在。")
        return doc

    @app.delete("/api/plans/{plan_id}", status_code=204)
    def delete_plan(plan_id: str, user=Depends(member)):
        if not re.fullmatch("[0-9a-f]{32}", plan_id) or not app.state.plan_service.delete(user["id"], plan_id):
            raise HTTPException(404, "方案不存在。")

    @app.get("/api/plans/{plan_id}/trace")
    def trace(plan_id: str, user=Depends(member)):
        if not re.fullmatch("[0-9a-f]{32}", plan_id) or not store.plan(user["id"], plan_id):
            raise HTTPException(404, "方案不存在。")
        try:
            document = app.state.documents.get(user["id"], plan_id)
        except Exception:
            raise HTTPException(503, "执行文档暂时无法读取，请稍后重试。") from None
        if document is None:
            return JSONResponse(status_code=202, content={"status": "pending", "detail": "执行文档正在同步。"})
        return document

    @app.get("/api/records")
    def records(user=Depends(member), page: PAGE = 1, size: SIZE = 8):
        rows, total = store.records(user["id"], page, size)
        return paginated(rows, total, page, size)

    @app.post("/api/records", status_code=201)
    def log_record(payload: Record, user=Depends(member)):
        return {"id": store.log_meal(user["id"], payload.model_dump())}

    @app.post("/api/records/actual", status_code=201)
    def create_actual_record(payload: ActualRecord, user=Depends(member)):
        if payload.eaten_on > date.today():
            raise Invalid("不能记录未来的就餐日期。")
        return store.save_actual_record(user["id"], estimate_record(payload.model_dump(), store, app.state.intent_client))

    @app.put("/api/records/{record_id}")
    def update_record(record_id: ID, payload: ActualRecord, source: Literal["catalog", "manual"] = "catalog", user=Depends(member)):
        if payload.eaten_on > date.today():
            raise Invalid("不能记录未来的就餐日期。")
        if not store.owns_record(user["id"], record_id, source):
            raise HTTPException(404, "记录不存在。")
        result = store.save_actual_record(user["id"], estimate_record(payload.model_dump(), store, app.state.intent_client), source, record_id)
        if result is None:
            raise HTTPException(404, "记录不存在。")
        return result

    @app.delete("/api/records/{record_id}", status_code=204)
    def delete_record(record_id: ID, source: Literal["catalog", "manual"] = "catalog", user=Depends(member)):
        if not store.delete_record(user["id"], record_id, source):
            raise HTTPException(404, "记录不存在。")

    @app.get("/api/stats")
    def stats(user=Depends(member), days: int = Query(7, ge=1, le=30)):
        return dashboard_stats(store, user["id"], date.today(), days)

    app.mount("/images", StaticFiles(directory=images, check_dir=False), name="images")
    app.mount("/", StaticFiles(directory=ROOT / "frontend", html=True), name="frontend")
    return app
