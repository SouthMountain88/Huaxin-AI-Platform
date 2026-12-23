"""Management API only. No inference endpoints or background services."""

import logging
from contextlib import asynccontextmanager
from time import monotonic
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.control import (  # noqa: F401
    admin,
    auth,
    keys,
    monitoring,
    registration,
    reports,
    transfers,
)
from app.control.shared import Problem
from app.core.config import get_settings
from app.core.model_config import load_model_config, validate_model_registry
from app.db.models import Model
from app.db.session import get_engine

log = logging.getLogger("uvicorn.error")


def check_registry():
    cfg = get_settings()
    config = cfg.catalogue if cfg.env == "phase5_real" else load_model_config()
    with get_engine().connect() as connection:
        if connection.scalar(text("SELECT version_num FROM alembic_version")) != "20261221_0006":
            raise RuntimeError("Database migration is not current.")
        validate_model_registry(config, connection.execute(select(Model.__table__)).mappings())
    return config


@asynccontextmanager
async def lifespan(app):
    app.state.models = check_registry()
    yield
    get_engine().dispose()


app = FastAPI(
    title="华芯 AI 平台 · 管理服务",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
app.include_router(auth.router, prefix="/api/v1")
app.include_router(admin.router, prefix="/api/v1")
app.include_router(keys.admin, prefix="/api/v1")
app.include_router(keys.me, prefix="/api/v1")
app.include_router(reports.me, prefix="/api/v1")
app.include_router(reports.admin, prefix="/api/v1")


def error(request, status, code, message, **details):
    return JSONResponse(
        {"code": code, "message": message, "request_id": str(request.state.request_id), **details},
        status_code=status,
    )


@app.exception_handler(Problem)
async def failed(request, exc):
    return error(request, exc.status, exc.code, exc.message)


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    # Never echo extra field names, raw values, validator context or request bodies.
    fields = []
    for issue in exc.errors()[:10]:
        loc = issue["loc"]
        if issue["type"] == "extra_forbidden":
            loc = (*loc[:-1], "unknown")
        fields.append(".".join(map(str, loc)))
    return error(request, 422, "invalid_field", "请检查必填项、字段格式及取值范围", fields=fields)


@app.exception_handler(IntegrityError)
async def integrity_error(request, exc):
    return error(request, 409, "state_conflict", "账号已存在或操作与当前状态冲突")


@app.exception_handler(SQLAlchemyError)
async def db_error(request, exc):
    log.error("database error request_id=%s type=%s", request.state.request_id, type(exc).__name__)
    return error(request, 503, "database_unavailable", "数据库暂不可用，请稍后重试")


@app.middleware("http")
async def http_boundary(request: Request, call_next):
    start = monotonic()
    request.state.request_id = uuid4()
    try:
        if (
            request.method not in {"GET", "HEAD", "OPTIONS"}
            and request.headers.get("origin") != get_settings().frontend_origin
        ):
            response = error(request, 403, "origin_invalid", "请求来源未获授权")
        else:
            response = await call_next(request)
    except Exception as exc:  # noqa: BLE001 - sanitize all unhandled errors at HTTP boundary
        log.error(
            "internal error request_id=%s type=%s", request.state.request_id, type(exc).__name__
        )
        response = error(request, 500, "internal_error", "服务处理失败")
    response.headers["X-Request-ID"] = str(request.state.request_id)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    route = getattr(request.scope.get("route"), "path", "unmatched")
    log.info(
        "request_id=%s %s %s status=%s duration_ms=%.1f",
        request.state.request_id,
        request.method,
        route,
        response.status_code,
        (monotonic() - start) * 1000,
    )
    return response


@app.get("/internal/live")
def live():
    return {"status": "ok"}


@app.get("/internal/ready")
def ready():
    check_registry()
    return {"status": "ready"}
