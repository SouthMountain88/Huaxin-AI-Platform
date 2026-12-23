"""Use day buckets for historical totals, and request facts for current exposure and percentiles."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.models import ApiKey, AuditLog, QuotaPolicy, SystemSettings, User
from app.db.models import ApiRequestLog as Log
from app.db.models import UsageDaily as Daily
from app.gateway.ledger import SH, guard

from .admin import result_page
from .auth import Active, require_admin
from .examples import examples
from .keys import grants, policy
from .shared import DB, Problem, now

me = APIRouter(prefix="/me")
admin = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)])


@me.get("/models")
def models(request: Request, db: DB, actor: Active, include_examples: bool = False):
    allowed = grants(db, actor.id)
    settings = db.get(SystemSettings, 1)
    _, caps = policy(db, QuotaPolicy.user_id == actor.id, settings)
    public = {
        "model_id",
        "display_name",
        "deployment",
        "model_type",
        "endpoint",
        "max_body_bytes",
        "max_input_bytes",
        "max_response_bytes",
        "max_context_tokens",
        "max_output_tokens",
        "max_top_n",
        "max_batch_size",
        "default_top_n",
        "embedding_dimension",
        "allowed_roles",
        "content_types",
        "temperature",
        "top_p",
        "supports_stream",
        "supports_usage",
        "supported_parameters",
    }
    items = []
    docs = []
    for spec in request.app.state.models.models:
        if spec.model_id not in allowed and actor.role != "admin":
            continue
        row = spec.model_dump(include=public)
        for key in ("max_input_bytes", "max_output_tokens"):
            if key in row:
                row[key] = min(row[key], caps[key])
        if spec.model_type == "llm":
            row["thinking_default"] = spec.thinking.default
            row["thinking_supported"] = spec.thinking.allow_explicit
        row["timeout_seconds"] = min(spec.total_timeout_seconds, settings.request_timeout_seconds)
        if include_examples:
            docs.append(row | {"examples": examples(row, get_settings().api_base_url)})
        if spec.model_id in allowed:
            items.append(row)
    return result_page(items, 1, 20, len(items)) | {
        "quota": caps,
        "profile": request.app.state.models.profile,
        "base_url": get_settings().api_base_url,
        "documentation": docs,
    }


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    start: str | None = Field(None, alias="from")
    end: str | None = Field(None, alias="to")
    period: Literal["today", "month"] = "today"
    user_id: UUID | None = None
    api_key_id: UUID | None = None
    model_id: str | None = Field(None, max_length=128)
    account_type: Literal["person", "service"] | None = None
    channel: Literal["api_key", "probe", "playground"] | None = None
    page: int = Field(1, ge=1, le=1000000)
    page_size: int = Field(20, ge=1, le=100)


class History(Filters):
    status: (
        Literal["in_progress", "succeeded", "failed", "disconnected", "timeout", "rejected"] | None
    ) = None
    token_source: Literal["actual", "estimated", "unknown"] | None = None
    error_type: str | None = None
    request_id: UUID | None = None


class Totals(Filters):
    group_by: Literal["day", "all", "user", "key", "model", "channel", "account_type"] = "model"


def bounds(q):
    today = now().astimezone(SH).date()

    def stamp(v, default):
        if not v:
            return datetime.combine(default, time.min, SH)
        if len(v) == 10:
            return datetime.combine(date.fromisoformat(v), time.min, SH)
        value = datetime.fromisoformat(v)
        if value.tzinfo is None:
            raise ValueError
        return value.astimezone(SH)

    try:
        left = stamp(q.start, today if q.period == "today" else today.replace(day=1))
        right = stamp(q.end, today + timedelta(days=1))
        if left >= right or (
            isinstance(q, Totals) and (left.time() != time.min or right.time() != time.min)
        ):
            raise ValueError
        return left, right
    except (ValueError, OverflowError):
        raise Problem(
            422, "invalid_field", "请检查时间范围，汇总按上海自然日查询，结束日期不包含在内"
        ) from None


def scope(q, actor, db, request):
    if request.url.path.startswith("/api/v1/me/"):
        if q.user_id or q.account_type or getattr(q, "group_by", None) in ("user", "account_type"):
            raise Problem(422, "invalid_field", "不允许指定其他身份范围")
        q.user_id = actor.id
        if q.api_key_id and not db.scalar(
            select(ApiKey.id).where(ApiKey.id == q.api_key_id, ApiKey.user_id == actor.id)
        ):
            raise Problem(404, "not_found", "Key 不存在")


def where(q, table, start, end):
    result = (
        [table.created_at >= start, table.created_at < end]
        if table is Log
        else [Daily.usage_date >= start.date(), Daily.usage_date < end.date()]
    )
    for key in (
        "user_id",
        "api_key_id",
        "model_id",
        "channel",
        "request_id",
        "status",
        "token_source",
        "error_type",
    ):
        v = getattr(q, key, None)
        if v is not None:
            result.append(getattr(table, key) == v)
    if q.account_type:
        result.append(User.account_type == q.account_type)
    return result


def display(log, account_type, owner, prefix):
    return {col.name: getattr(log, col.name) for col in Log.__table__.columns} | {
        "account_type": account_type,
        "owner": owner,
        "key_prefix": prefix,
    }


@me.get("/requests/{rid}")
@admin.get("/requests/{rid}")
def detail(rid: UUID, request: Request, actor: Active, db: DB):
    stmt = (
        select(Log, User.account_type, User.display_name, ApiKey.key_prefix)
        .join(User, User.id == Log.user_id)
        .outerjoin(ApiKey, ApiKey.id == Log.api_key_id)
        .where(Log.request_id == rid)
    )
    if request.url.path.startswith("/api/v1/me/"):
        stmt = stmt.where(Log.user_id == actor.id)
    item = db.execute(stmt).first()
    if not item:
        raise Problem(404, "not_found", "没有对应调用记录")
    return display(*item)


@me.get("/requests")
@admin.get("/requests")
def requests(request: Request, actor: Active, db: DB, q: Annotated[History, Query()]):
    scope(q, actor, db, request)
    stmt = (
        select(Log, User.account_type, User.display_name, ApiKey.key_prefix)
        .join(User, User.id == Log.user_id)
        .outerjoin(ApiKey, ApiKey.id == Log.api_key_id)
        .where(*where(q, Log, *bounds(q)))
    )
    count = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.execute(
        stmt.order_by(Log.created_at.desc(), Log.request_id.desc())
        .offset((q.page - 1) * q.page_size)
        .limit(q.page_size)
    )
    return result_page([display(*r) for r in rows], q.page, q.page_size, count)


def group(table, key):
    if key == "all":
        return func.concat("total", "")
    if key == "day":
        return (
            Daily.usage_date
            if table is Daily
            else func.date(func.timezone("Asia/Shanghai", Log.created_at))
        )
    if key == "account_type":
        return User.account_type
    return getattr(
        table,
        {"user": "user_id", "model": "model_id", "channel": "channel", "key": "api_key_id"}[key],
    )


def rollup(db, q, start, end):
    # The same snapshot supplies settled, rejected and in-flight data.
    g = group(Daily, q.group_by).label("bucket")
    sums = [
        c
        for c in Daily.__table__.columns
        if c.name.endswith(("_count", "_tokens", "_samples", "_sum_ms"))
    ]
    sums = [c for c in sums if c.name != "total_tokens"]
    day = (
        select(
            g,
            *(func.sum(c).label(c.name) for c in sums),
            func.sum(Daily.total_tokens)
            .filter(Daily.token_source == "actual")
            .label("actual_tokens"),
            func.sum(Daily.total_tokens)
            .filter(Daily.token_source == "estimated")
            .label("estimated_tokens"),
            func.sum(Daily.request_count)
            .filter(Daily.token_source == "unknown")
            .label("unknown_count"),
            func.max(Daily.last_request_at).label("last_request_at"),
        )
        .select_from(Daily)
        .join(User)
        .where(*where(q, Daily, start, end))
        .group_by(g)
        .subquery()
    )
    active = Log.status == "in_progress"
    g2 = group(Log, q.group_by).label("bucket")
    good = (Log.status == "succeeded") & Log.latency_ms.is_not(None)
    details = (
        select(
            g2,
            func.count().filter(active).label("in_progress"),
            func.sum(Log.reserved_tokens).filter(active).label("reserved_tokens"),
            func.count()
            .filter(active & Log.reserved_tokens.is_(None))
            .label("reserved_unknown_count"),
            func.count().filter(Log.status == "rejected").label("rejected_count"),
            func.count().filter(good).label("samples"),
            func.count()
            .filter((Log.status == "rejected") & (Log.status_code == 429))
            .label("limited_count"),
            func.avg(Log.ttft_ms).filter(good).label("ttft_ms"),
            func.count(Log.ttft_ms).filter(good).label("ttft_samples"),
            func.percentile_cont(0.95).within_group(Log.latency_ms).filter(good).label("p95_ms"),
        )
        .select_from(Log)
        .join(User)
        .where(*where(q, Log, start, end))
        .group_by(g2)
        .subquery()
    )
    # Cast before joining to give the NULL Key bucket a distinct, non-UUID key.
    from sqlalchemy import String, cast

    def marker(col):
        return func.coalesce(cast(col, String), "no_key")

    join = day.join(details, marker(day.c.bucket) == marker(details.c.bucket), full=True)
    bucket = func.coalesce(day.c.bucket, details.c.bucket).label("group")
    rows = (
        db.execute(
            select(bucket, *(c for table in [day, details] for c in table.c if c.name != "bucket"))
            .select_from(join)
            .order_by(bucket)
        )
        .mappings()
        .all()
    )
    items = [dict(r) for r in rows]
    if q.group_by in ("user", "key"):
        model = User if q.group_by == "user" else ApiKey
        name = User.display_name if model == User else ApiKey.key_prefix
        labels = dict(
            db.execute(
                select(model.id, name).where(
                    model.id.in_([r["group"] for r in items if r["group"]])
                )
            ).all()
        )
        for item in items:
            item["label"] = labels.get(item["group"], "会话")
        items.sort(
            key=lambda x: (x["actual_tokens"] or 0) + (x["estimated_tokens"] or 0), reverse=True
        )
    return items


def format_stats(row):
    row = {k: int(v) if isinstance(v, Decimal) and k != "ttft_ms" else v for k, v in row.items()}
    for k, v in row.items():
        if (
            v is None
            and (k.endswith(("_samples", "_count", "_sum_ms")) or k == "in_progress")
            and k not in ("vector_count", "scored_document_count")
        ):
            row[k] = 0
    if row.get("ttft_ms") is not None:
        row["ttft_ms"] = round(float(row["ttft_ms"]), 2)
    count = row["request_count"]
    success = row["success_count"]
    samples = row["latency_samples"]
    known = [row[k] for k in ("actual_tokens", "estimated_tokens") if row[k] is not None]
    row["known_tokens"] = sum(known) if known else None
    row["success_rate"] = success / count if count else None
    row["failure_rate"] = (count - success) / count if count else None
    row["average_ms"] = row["latency_sum_ms"] / samples if samples else None
    if not samples or row.get("samples") != samples:
        row["p95_ms"] = None
        row["p95_reason"] = "incomplete_detail" if samples else "no_samples"
    return {
        k: str(v) if isinstance(v, int) and (k.endswith("_tokens") or v > 9007199254740991) else v
        for k, v in row.items()
        if k != "samples"
    }


@me.get("/usage")
@admin.get("/usage")
def usage(request: Request, actor: Active, db: DB, q: Annotated[Totals, Query()]):
    scope(q, actor, db, request)
    start, end = bounds(q)
    rows = rollup(db, q, start, end)
    offset = (q.page - 1) * q.page_size
    items = [format_stats(r) for r in rows[offset : offset + q.page_size]]
    report = result_page(items, q.page, q.page_size, len(rows))
    report.update({"from": start, "to": end, "timezone": "Asia/Shanghai", "group_by": q.group_by})
    if q.user_id and q.model_id:
        event = guard(db, q.user_id, q.model_id)
        target = f"{q.user_id}/{q.model_id}"
        report["metering"] = {
            "state": event.action if event else "normal",
            "last_alert_at": db.scalar(
                select(func.max(AuditLog.created_at)).where(
                    AuditLog.target_id == target, AuditLog.action == "meter.pause"
                )
            ),
        }
    return report
