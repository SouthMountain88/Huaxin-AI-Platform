"""All write paths lock the owner before the key/request. Never hold a session over inference."""

import logging
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.control.shared import now
from app.db.models import ApiRequestLog as Log
from app.db.models import AuditLog, Model, User
from app.db.models import UsageDaily as Daily

from .meter import Meter
from .protocol import Reject

SH = ZoneInfo("Asia/Shanghai")
log = logging.getLogger("uvicorn.error")


def usage_check(db, uid, kid, limits, at):
    day = at.astimezone(SH).date()
    month = day.replace(day=1)
    midnight = datetime.combine(day, time.min, SH)
    first = midnight.replace(day=1)
    tomorrow = midnight + timedelta(days=1)
    next_month = (first + timedelta(days=32)).replace(day=1)
    for ident, policy in ((None, limits[0]), (kid, limits[1])):
        if not policy:
            continue
        settled = [
            Daily.user_id == uid,
            Daily.usage_date >= month,
            Daily.usage_date < next_month.date(),
            Daily.token_source.in_(["actual", "estimated"]),
        ]
        inflight = [
            Log.user_id == uid,
            Log.status == "in_progress",
            Log.created_at >= first,
            Log.created_at < next_month,
        ]
        if ident:
            settled.append(Daily.api_key_id == ident)
            inflight.append(Log.api_key_id == ident)

        def total(column, where):
            return select(func.coalesce(func.sum(column), 0)).where(*where).scalar_subquery()

        daily, monthly = db.execute(
            select(
                total(Daily.total_tokens, [*settled, Daily.usage_date == day])
                + total(
                    Log.reserved_tokens,
                    [*inflight, Log.created_at >= midnight, Log.created_at < tomorrow],
                ),
                total(Daily.total_tokens, settled) + total(Log.reserved_tokens, inflight),
            )
        ).one()
        for value, cap, end in (
            (daily, "daily_tokens", tomorrow),
            (monthly, "monthly_tokens", next_month),
        ):
            if value >= policy[cap]:
                raise Reject(
                    429,
                    "daily_quota" if cap == "daily_tokens" else "monthly_quota",
                    int((end - at).total_seconds()) + 1,
                    "key" if ident else "user",
                )


def guard(db, uid, model):
    return db.scalar(
        select(AuditLog)
        .where(AuditLog.target_type == "metering", AuditLog.target_id == f"{uid}/{model}")
        .order_by(AuditLog.id.desc())
        .limit(1)
    )


def event(db, row, action, at, history=None):
    db.add(
        AuditLog(
            request_id=row.request_id,
            actor_id=row.user_id,
            action="meter." + action,
            target_type="metering",
            target_id=f"{row.user_id}/{row.model_id}",
            result="success",
            created_at=at,
            after_data={"unknown_at": history or []},
        )
    )


def try_meter(db, row, at):
    state = guard(db, row.user_id, row.model_id)
    if state and state.action == "meter.trial":
        raise Reject(429, "metering_unavailable")
    if state and state.action == "meter.pause":
        left = (state.created_at + timedelta(minutes=5) - at).total_seconds()
        if left > 0:
            raise Reject(429, "metering_unavailable", int(left) + 1)
        event(db, row, "trial", at)


def update_meter(db, row, at):
    state = guard(db, row.user_id, row.model_id)
    if state and state.action == "meter.pause":
        return
    trial = state and state.action == "meter.trial"
    if trial and state.request_id != row.request_id:
        return
    if row.token_source != "unknown":
        if state and state.action != "meter.reset":
            event(db, row, "reset", at)
        return
    previous = (state.after_data or {}).get("unknown_at", []) if state else []
    history = [t for t in previous if t >= at.timestamp() - 600] + [at.timestamp()]
    if trial or len(history) >= 3:
        event(db, row, "pause", at)
        log.warning(
            "metering_unavailable request_id=%s user=%s model=%s",
            row.request_id,
            row.user_id,
            row.model_id,
        )
    else:
        event(db, row, "unknown", at, history)


def aggregate(db, row):
    key = {
        "user_id": row.user_id,
        "usage_date": row.created_at.astimezone(SH).date(),
        "model_id": row.model_id,
        "channel": row.channel,
        "token_source": row.token_source,
    }
    if row.api_key_id:
        key["api_key_id"] = row.api_key_id
    values = {
        "request_count": 1,
        "total_tokens": row.total_tokens,
        "success_count": int(row.status == "succeeded"),
        "failed_count": int(row.status == "failed"),
        "timeout_count": int(row.status == "timeout"),
        "disconnected_count": int(row.status == "disconnected"),
    }
    for part in ("input", "output", "query", "document"):
        source = getattr(row, part + "_source")
        if source == "unknown":
            values[part + "_unknown_count"] = 1
        elif source:
            values[f"{part}_{source}_tokens"] = getattr(row, part + "_tokens")
    for part in ("vector", "scored_document"):
        n = getattr(row, part + "_count")
        if n is not None:
            values[part + "_count"] = n
            values[part + "_samples"] = 1
    if row.status == "succeeded" and row.latency_ms is not None:
        values.update(latency_sum_ms=row.latency_ms, latency_samples=1)
    statement = insert(Daily).values(**key, **values, last_request_at=row.created_at)
    updates = {
        k: func.coalesce(getattr(Daily, k), 0) + v for k, v in values.items() if v is not None
    }
    updates["last_request_at"] = func.greatest(Daily.last_request_at, row.created_at)
    db.execute(
        statement.on_conflict_do_update(
            index_elements=list(key),
            index_where=Daily.api_key_id.is_not(None)
            if row.api_key_id
            else Daily.api_key_id.is_(None),
            set_=updates,
        )
    )


def probe_event(db, row):
    if row.channel == "probe":
        db.add(
            AuditLog(
                request_id=row.request_id,
                actor_id=row.user_id,
                action="model.probe",
                target_type="model",
                target_id=row.model_id or "unknown",
                result="success" if row.status == "succeeded" else "failure",
                error_type=row.error_type,
            )
        )


def finish(engine, rid, values):
    values = values.copy()
    answer = values.pop("_reply", None)
    with Session(engine) as db, db.begin():
        uid = db.scalar(
            select(Log.user_id).where(Log.request_id == rid, Log.status == "in_progress")
        )
        if not uid:
            return False
        db.execute(select(User.id).where(User.id == uid).with_for_update())
        row = db.scalar(
            update(Log)
            .where(Log.request_id == rid, Log.status == "in_progress")
            .values(**values, reserved_tokens=None)
            .returning(Log)
        )
        if row is None:
            return False
        if row.channel == "playground":
            from .history import finish as finish_message

            finish_message(db, rid, row.status, answer)
        aggregate(db, row)
        update_meter(db, row, now())
        probe_event(db, row)
    return True


def recover(engine):
    # Only after BOTH process ownership and the DB session lock are proven.
    while True:
        with Session(engine) as db:
            pending = db.execute(
                select(Log.request_id, Model.model_type)
                .join(Model)
                .where(Log.status == "in_progress")
                .order_by(Log.created_at, Log.request_id)
                .limit(100)
            ).all()
        if not pending:
            return
        for rid, kind in pending:
            finish(
                engine,
                rid,
                Meter(kind).values(False)
                | {"status": "disconnected", "error_type": "gateway_restart"},
            )


def lookup_status(engine, rid):
    with Session(engine) as db:
        return db.scalar(select(Log.status).where(Log.request_id == rid))
