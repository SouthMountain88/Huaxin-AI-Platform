"""Authenticate, compute a nonblocking budget, then recheck under short row locks."""

import re
from dataclasses import dataclass
from time import monotonic

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.control.auth import require_active, require_admin, require_session
from app.control.keys import grants, policy, state
from app.control.shared import Problem, now
from app.core.config import get_settings
from app.core.security import digest
from app.db.models import ApiKey, Model, QuotaPolicy, SystemSettings, User
from app.db.models import ApiRequestLog as Log

from . import history
from .ledger import probe_event, try_meter, usage_check
from .protocol import Reject, prepare, require


@dataclass
class Plan:
    row: Log
    slots: list
    rates: list
    limits: tuple
    timeout: float
    body: dict
    meter: object
    analysis: object | None = None
    thread: object | None = None


def identity(request, db, channel, lock=False):
    if channel != "api_key":
        require(
            request.headers.get("origin") == get_settings().frontend_origin, "origin_invalid", 403
        )
        try:
            logged = require_session(request, db)
            user = require_active(logged)
            request.state.session_id = logged.session.id
            if channel == "probe":
                require_admin(user)
        except Problem as exc:
            raise Reject(exc.status, exc.code) from None
        if lock:
            user = db.get(User, user.id, with_for_update=True, populate_existing=True)
            db.refresh(logged.session, with_for_update=True)
            require(
                not user.disabled_at
                and not user.deleted_at
                and not user.must_change_password
                and not logged.session.revoked_at
                and logged.session.expires_at > now(),
                "session_expired",
                401,
            )
            require(channel != "probe" or user.role == "admin", "forbidden", 403)
        return user, None
    headers = request.headers.getlist("authorization")
    require(len(headers) == 1, "invalid_api_key", 401)
    m = re.fullmatch(r"(?i:Bearer) (hx_[A-Za-z0-9_-]{43})", headers[0])
    require(m, "invalid_api_key", 401)
    lookup = select(ApiKey).where(ApiKey.key_digest == digest(m[1]))
    uid = db.scalar(lookup.with_only_columns(ApiKey.user_id))
    require(uid, "invalid_api_key", 401)
    user = db.get(User, uid, with_for_update=lock)
    key = db.scalar(lookup.with_for_update() if lock else lookup)
    require(
        user
        and key
        and not user.disabled_at
        and not user.deleted_at
        and state(key, now()) == "active",
        "invalid_api_key",
        401,
    )
    return user, key


def catalogue(engine, request):
    with Session(engine) as db:
        u, k = identity(request, db, "api_key")
        return sorted(grants(db, u.id, k.id))


def reject_row(db, row, exc):
    row.status = "rejected"
    row.error_type = exc.code
    row.status_code = exc.status
    row.finished_at = now()
    row.reserved_tokens = None
    db.add(row)
    probe_event(db, row)
    db.commit()


def limits(db, u, key, m, s):
    _, up = policy(db, QuotaPolicy.user_id == u.id, s)
    kp = policy(db, QuotaPolicy.api_key_id == key.id, s)[1] if key else None
    slots = [
        (("global", "all"), s.global_max_concurrency),
        (("account_type", u.account_type), getattr(s, u.account_type + "_max_concurrency")),
        (("model", m.model_id), m.max_concurrency or s.global_max_concurrency),
        (("user", u.id), up["max_concurrency"]),
    ]
    rates = [(u.id, up["rpm"])]
    if kp:
        slots.append((("key", key.id), kp["max_concurrency"]))
        rates.append((key.id, kp["rpm"]))
    return slots, rates, (up, kp)


def preflight(engine, req, channel, spec, data, error):
    with Session(engine, expire_on_commit=False) as db:
        u, k = identity(req, db, channel)
        s = db.get(SystemSettings, 1)
        name = data.get("model")
        m = (
            db.get(Model, name)
            if isinstance(name, str) and name.isascii() and len(name) <= 128 and not "\0" in name
            else None
        )
        row = Log(
            request_id=req.state.request_id,
            user_id=u.id,
            api_key_id=k.id if k else None,
            channel=channel,
            model_id=m.model_id if m else None,
            model_name=m.display_name if m else None,
            endpoint=spec.endpoint if spec else "/probe",
            created_at=now(),
            status="in_progress",
            user_version=u.version,
            settings_version=s.version,
            key_version=k.version if k else None,
            model_version=m.version if m else None,
        )
        try:
            if error:
                raise error
            require(isinstance(name, str) and name)
            require(m, "model_not_found", 404)
            require(spec and spec.model_id == name, "model_endpoint_mismatch")
            require(name in grants(db, u.id, row.api_key_id), "model_forbidden", 403)
            if channel == "playground" and spec.model_type != "llm":
                require(u.role == "admin", "model_forbidden", 403)
            slots, rates, policies = limits(db, u, k, m, s)
            minimum = {field: min(q[field] for q in policies if q) for field in policies[0]}
            analysis = None
            measurement = None
            timeout = min(s.request_timeout_seconds, spec.total_timeout_seconds)
            thread = None
            if "thread" in data:
                require(
                    channel == "playground"
                    and spec.model_type == "llm"
                    and not ({"attachments", "analysis_id"} & data.keys())
                )
                thread = history.resolve(
                    engine, (u.id, req.state.session_id), data, req.app.state.gateway.files
                )
                if thread.position:
                    measurement = history.fit(data, thread, spec, minimum)
            if "attachments" in data or "analysis_id" in data:
                require(
                    channel == "playground" and spec.model_type == "llm", "model_forbidden", 403
                )
                store = req.app.state.gateway.files
                owner = (u.id, req.state.session_id)
                if "analysis_id" in data:
                    analysis = store.claim(owner, data)
                else:
                    analysis = store.analyze(owner, data, spec, minimum)
                    require(analysis.calls == 1, "summary_confirmation", 409)
                thread = getattr(analysis, "thread", None)
                data = analysis.next_payload()
                if analysis.cursor < len(analysis.stages):
                    measurement = analysis.stages[analysis.cursor].snapshot
                timeout = min(timeout, analysis.until - monotonic())
                require(timeout > 0, "analysis_expired", 409)
            snapshot = {}
            body, row.reserved_tokens, meter = prepare(
                spec,
                data,
                minimum,
                channel,
                get_settings().mock_estimates,
                snapshot,
                measurement=measurement,
                cancel=getattr(req.state, "decode_cancel", None),
            )
            if analysis and analysis.calls > 1:
                require(
                    snapshot
                    and analysis.spent + snapshot["prompt_tokens"] + body["max_tokens"]
                    <= analysis.token_limit,
                    "summary_limit",
                    413,
                )
            return Plan(
                row,
                slots,
                rates,
                policies,
                timeout,
                body,
                meter,
                analysis,
                thread,
            )
        except Reject as exc:
            reject_row(db, row, exc)
            raise


def cancel_before_register(engine, req, channel, spec, data):
    with Session(engine) as db:
        if db.scalar(select(Log.status).where(Log.request_id == req.state.request_id)):
            return
    try:
        preflight(engine, req, channel, spec, data, Reject(499, "client_disconnected"))
    except Reject:
        pass


def reject_plan(engine, plan, exc):
    with Session(engine) as db:
        reject_row(db, plan.row, exc)


def register(engine, request, plan, lease):
    row = plan.row
    with Session(engine, expire_on_commit=False) as db:
        try:
            u, k = identity(request, db, row.channel, True)
            s = db.get(SystemSettings, 1)
            m = db.get(Model, row.model_id)
            require(
                (u.id, k.id if k else None) == (row.user_id, row.api_key_id),
                "identity_changed",
                401,
            )
            require(m.model_id in grants(db, u.id, row.api_key_id), "model_forbidden", 403)
            require(
                (u.version, k.version if k else None, m.version, s.version)
                == (row.user_version, row.key_version, row.model_version, row.settings_version)
                and (plan.slots, plan.rates, plan.limits) == limits(db, u, k, m, s),
                "policy_changed",
                409,
            )
            at = now()
            row.created_at = at
            usage_check(db, u.id, row.api_key_id, plan.limits, at)
            try_meter(db, row, at)
        except Reject as exc:
            reject_row(db, row, exc)
            raise
        if not lease.check():
            raise Reject(503, "admission_unavailable")
        db.add(row)
        office_id = getattr(request.state, "office_job", None)
        if office_id is not None:
            from app.office.service import link_request

            db.flush()
            link_request(db, office_id, row.request_id)
        if k:
            k.last_used_at = at
        if plan.thread:
            history.commit(db, plan, request.app.state.gateway.files)
        else:
            db.commit()
