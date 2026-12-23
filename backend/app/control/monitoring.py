import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Literal

import httpx
from fastapi import Query, Request
from pydantic import Field
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.model_config import load_model_config
from app.db.models import ApiRequestLog, Model, SystemSettings, UsageDaily
from app.gateway.ledger import SH
from app.monitor.history import history
from app.monitor.service import PORT, SOCKET

from .admin import router
from .auth import Admin
from .schemas import Body
from .shared import DB, Problem, audit, match_version, now


def fetch(kind):
    collector = kind == "snapshot"
    if get_settings().env == "phase5_real":
        # No cross-environment calls to the Mock collector or Gateway.
        if collector or kind != "concurrency":
            return None
        try:
            with httpx.Client(trust_env=False, timeout=0.7) as client:
                r = client.get("http://127.0.0.1:18580/internal/concurrency")
                if r.status_code == 200 and r.json().get("profile") == "phase5_real":
                    return r.json()
        except (ValueError, httpx.HTTPError):
            pass
        return None
    if not collector and get_settings().env != "test":
        return None
    uds = SOCKET if sys.platform.startswith("linux") and collector else None
    base = "http://localhost" if uds else "http://127.0.0.1:" + str(PORT if collector else 18280)
    try:
        with httpx.Client(
            base_url=base, transport=httpx.HTTPTransport(uds=uds), trust_env=False, timeout=0.7
        ) as client:
            r = client.get("/internal/" + kind)
            if r.status_code == 200:
                return r.json()
    except (ValueError, httpx.HTTPError):
        pass
    return None


def current(stamp, age):
    try:
        return -2 <= (now() - datetime.fromisoformat(stamp)).total_seconds() <= age
    except (ValueError, TypeError):
        return False


def live():
    mode = get_settings().monitor_mode
    with ThreadPoolExecutor(2) as pool:
        data, gw = pool.map(fetch, ("snapshot", "concurrency"))
    if not data or data.get("mode") != mode:
        data = {"mode": mode, "status": "unavailable", "cards": [], "host": None, "health": {}}
    elif data.get("at") and not current(data["at"], 3 * data["interval"]):
        data["status"] = "stale"
    for item in data["health"].values():
        if item.get("at") and not current(item["at"], data.get("interval", 5) * 3):
            item["status"] = "stale"
    data["gateway"] = gw if gw and current(gw.get("timestamp"), 15) else None
    return data


def summary(db, model=None, days=1):
    day = now().astimezone(SH).date()
    d = UsageDaily
    stmt = (
        select(
            d.model_id,
            func.sum(d.request_count),
            func.sum(d.success_count),
            func.sum(d.total_tokens),
            func.sum(d.request_count).filter(d.token_source == "unknown"),
        )
        .where(d.usage_date.between(day - timedelta(days=days - 1), day))
        .group_by(d.model_id)
    )
    if model:
        stmt = stmt.where(d.model_id == model)
    return {
        k: {
            "count": int(n),
            "success": int(s),
            "tokens": str(t) if t is not None else None,
            "unknown": int(u or 0),
        }
        for k, n, s, t, u in db.execute(stmt)
    }


def overview(db):
    data = live()
    conf = db.get(SystemSettings, 1)
    stats = summary(db)
    return {
        "monitor": data,
        "usage": stats,
        "limit": conf.global_max_concurrency,
        "version": conf.version,
        "assignments": {m.model_id: m.gpu_indices for m in db.scalars(select(Model))},
    }


def get_model(db, mid):
    m = db.get(Model, mid)
    if not m:
        raise Problem(404, "not_found", "模型不存在")
    return m


def cards(db, days=1):
    cfg = get_settings()
    specs = (cfg.catalogue if cfg.env == "phase5_real" else load_model_config()).models
    status = live()
    stats = summary(db, days=days)
    gw = status["gateway"]
    items = []
    for s in specs:
        m = get_model(db, s.model_id)
        items.append(
            dict(
                **s.model_dump(
                    include={
                        "model_id",
                        "display_name",
                        "model_type",
                        "endpoint",
                        "gpu_indices",
                        "embedding_dimension",
                        "max_context_tokens",
                        "max_body_bytes",
                        "max_input_bytes",
                        "max_output_tokens",
                        "max_response_bytes",
                        "max_batch_size",
                        "max_top_n",
                        "supported_parameters",
                        "total_timeout_seconds",
                    }
                ),
                # Historical evidence from PHASE2_REAL_ACCEPTANCE, independent of mock limits.
                verified_context={
                    "qwen3.8-27b": 16384,
                    "qwen3-embedding-4b": 8192,
                    "qwen3-reranker-0.6b": 8192,
                }.get(m.model_id),
                verified_dimension=2560 if m.model_id == "qwen3-embedding-4b" else None,
                mode=status["mode"],
                version=m.version,
                max_concurrency=m.max_concurrency,
                usage=stats.get(m.model_id),
                health=status["health"].get(m.model_id, {"status": "unchecked"}),
                active=gw["model"].get(m.model_id) if gw else None,
                observed=(gw or {}).get("versions", {}).get(m.model_id),
            )
        )
    return items


@router.get("/models/{mid}")
def model(mid: str, db: DB, days: int = Query(1, ge=1, le=30)):
    get_model(db, mid)
    return next(x for x in cards(db, days) if x["model_id"] == mid)


@router.get("/models/{mid}/health")
def check(mid: str, db: DB):
    get_model(db, mid)
    return live()["health"].get(mid, {"status": "unchecked"})


class Limit(Body):
    max_concurrency: int | None = Field(..., strict=True, gt=0, le=1000000)


@router.patch("/models/{mid}/limits", name="model.limits")
def change(mid: str, data: Limit, request: Request, db: DB, actor: Admin):
    m = db.get(Model, mid, with_for_update=True)
    if not m:
        raise Problem(404, "not_found", "模型不存在")
    match_version(request, m.version)

    def view():
        return {"version": m.version, "max_concurrency": m.max_concurrency}

    before = view()
    m.max_concurrency = data.max_concurrency
    m.version += 1
    result = view()
    audit(db, request, "model.limits", actor, "model", mid, before=before, after=result)
    db.commit()
    return result


@router.get("/metrics")
def metrics(
    db: DB,
    range: Literal["24h", "7d", "30d"] = "24h",
    gpu_index: int | None = None,
    metric: str | None = None,
    model_id: str | None = None,
):
    if model_id:
        get_model(db, model_id)
    data = history(db, now(), range, get_settings().monitor_mode, gpu_index, metric)
    hours = {"24h": 24, "7d": 168, "30d": 720}[range]
    step = 3600 if hours == 24 else 86400
    end = now().astimezone(SH).replace(minute=0, second=0, microsecond=0)
    end = end + timedelta(hours=1) if hours == 24 else end.replace(hour=0) + timedelta(days=1)
    start = end - timedelta(hours=hours)
    d = ApiRequestLog if hours == 24 else UsageDaily
    if hours == 24:
        ts = func.floor(func.extract("epoch", d.created_at) / 3600) * 3600
        n = func.count()
        where = [
            d.created_at >= start,
            d.created_at < end,
            d.status.notin_(("in_progress", "rejected")),
        ]
    else:
        ts = d.usage_date
        n = func.sum(d.request_count)
        where = [ts >= start.date(), ts < end.date()]
    if model_id:
        where.append(d.model_id == model_id)
    rows = db.execute(
        select(ts, d.model_id, n, func.sum(d.total_tokens), n.filter(d.token_source == "unknown"))
        .where(*where)
        .group_by(ts, d.model_id)
    )
    data["traffic"] = [
        {
            "ts": int(k)
            if hours == 24
            else int(datetime.combine(k, datetime.min.time(), SH).timestamp()),
            "model_id": m,
            "count": int(c),
            "tokens": str(t) if t is not None else None,
            "unknown": int(u or 0),
        }
        for k, m, c, t, u in rows
    ]
    return data | {
        "traffic_start": int(start.timestamp()),
        "traffic_end": int(end.timestamp()),
        "traffic_width": step,
    }
