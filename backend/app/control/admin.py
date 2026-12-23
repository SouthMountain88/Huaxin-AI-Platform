"""Personnel and platform administration. Authorization applies to the entire router."""

import logging
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.exc import SQLAlchemyError

from app.core.security import hasher
from app.db.models import (
    ApiKey,
    AuditLog,
    Model,
    QuotaPolicy,
    SystemSettings,
    User,
    UserModelPermission,
)

from .accounts import account_details, role_allows, usable_keys
from .auth import Admin, require_admin, revoke
from .schemas import ResetPassword, Role, SettingsPatch, UserCreate, UserPatch
from .shared import DB, Problem, audit, match_version, now


def record_rejection(request: Request, db: DB):
    try:
        yield
    except Exception as exc:
        if (
            request.method not in {"POST", "PATCH", "DELETE"}
            and request.scope["route"].name != "usage.export"
        ):
            raise
        # Roll back any partial update first. Do not copy body, raw URL or error details.
        db.rollback()
        action = request.scope["route"].name
        settings = action == "settings.update"
        try:
            target = str(UUID(request.path_params.get("uid", request.path_params.get("kid", ""))))
        except ValueError:
            target = "1" if settings else request.path_params.get("mid", "new")
        try:
            db.add(
                AuditLog(
                    actor_id=getattr(request.state, "actor_id", None),
                    request_id=request.state.request_id,
                    action=action,
                    target_type="settings"
                    if settings
                    else (
                        "model"
                        if action.startswith("model.")
                        else "usage"
                        if action == "usage.export"
                        else "api_key"
                        if action.startswith("key.")
                        else "user"
                    ),
                    target_id=target,
                    result="failure",
                    error_type=exc.code if isinstance(exc, Problem) else type(exc).__name__,
                )
            )
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            logging.getLogger("uvicorn.error").error(
                "audit unavailable request_id=%s", request.state.request_id
            )
        raise


router = APIRouter(
    prefix="/admin", dependencies=[Depends(record_rejection), Depends(require_admin)]
)
Page = Annotated[int, Query(ge=1, le=1000000)]
Size = Annotated[int, Query(ge=1, le=100)]
PERSON = (User.account_type == "person", User.deleted_at.is_(None))


def result_page(items, page, size, total):
    return {"items": items, "page": page, "page_size": size, "total": total}


def lookup(db, uid, request=None):
    if request:
        # Serialize rare account mutations, including simultaneous last-admin changes.
        db.execute(text("SELECT pg_advisory_xact_lock(723301)"))
    stmt = select(User).where(User.id == uid, *PERSON)
    if request:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    user = db.scalar(stmt)
    if not user:
        raise Problem(404, "not_found", "用户不存在")
    if request:
        match_version(request, user.version)
    return user


def preserve_admin(db, user):
    if user.role == "admin" and not user.disabled_at and user.password_hash:
        other = db.scalar(
            select(User.id)
            .where(
                *PERSON,
                User.id != user.id,
                User.role == "admin",
                User.disabled_at.is_(None),
                User.password_hash.is_not(None),
            )
            .limit(1)
        )
        if other is None:
            raise Problem(409, "last_admin", "请保留至少一名可登录的管理员")


def encode_password(secret):
    raw = secret.get_secret_value()
    if not raw.strip():
        raise Problem(422, "invalid_field", "临时密码不能全为空白")
    return hasher.hash(raw)


def assign(db, user, data, creating=False):
    uid = user.id
    if data.model_ids is not None:
        allowed = set(db.scalars(select(Model.model_id)))
        if not set(data.model_ids) <= allowed:
            raise Problem(422, "invalid_field", "模型授权包含未注册的模型")
        if any(not role_allows(user, mid) for mid in data.model_ids):
            raise Problem(422, "invalid_field", "普通员工仅可授权 Qwen3.8-27B")
        db.execute(delete(UserModelPermission).where(UserModelPermission.user_id == uid))
        db.add_all(UserModelPermission(user_id=uid, model_id=m) for m in data.model_ids)
    if creating or data.quota is not None:
        quota = db.scalar(select(QuotaPolicy).where(QuotaPolicy.user_id == uid))
        if quota is None:
            quota = QuotaPolicy(user_id=uid)
            db.add(quota)
        else:
            quota.version += 1
        if data.quota:
            for key, value in data.quota.model_dump(exclude_unset=True).items():
                setattr(quota, key, value)


def snapshot(row):
    return {k: row[k] for k in ("display_name", "role", "model_ids", "quota", "version")} | {
        "disabled": bool(row["disabled_at"]),
        "must_change_password": row["must_change_password"],
    }


def save(db, request, actor, user, before=None, frozen=0):
    if before is not None:
        user.version += 1
    db.flush()
    row = account_details(db, [user])[0]
    action = request.scope["route"].name
    after = snapshot(row)
    if action == "user.disable":
        after["frozen_key_count"] = frozen
    audit(db, request, action, actor, "user", user.id, before=before, after=after)
    db.commit()
    return row | {"frozen_key_count": frozen}


@router.get("/users")
def users(
    db: DB,
    page: Page = 1,
    page_size: Size = 20,
    q: str = Query("", max_length=128),
    role: Role | None = None,
    status: Literal["active", "disabled"] | None = None,
    account_type: Literal["person"] | None = None,
):
    filters = list(PERSON)
    if q.strip():
        filters.append(
            or_(
                User.username.icontains(q.strip(), autoescape=True),
                User.display_name.icontains(q.strip(), autoescape=True),
            )
        )
    if role:
        filters.append(User.role == role)
    if status:
        filters.append(
            User.disabled_at.is_(None) if status == "active" else User.disabled_at.is_not(None)
        )
    total = db.scalar(select(func.count()).select_from(User).where(*filters))
    rows = db.scalars(
        select(User)
        .where(*filters)
        .order_by(User.created_at.desc(), User.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return result_page(account_details(db, rows), page, page_size, total)


@router.get("/users/{uid}")
def detail(uid: UUID, db: DB):
    return account_details(db, [lookup(db, uid)])[0]


@router.post("/users", status_code=201, name="user.create")
def create(data: UserCreate, request: Request, db: DB, actor: Admin):
    from .registration import reserve_names

    reserve_names(db, [data.username.lower()])
    user = User(
        username=data.username.lower(),
        role=data.role,
        display_name=data.display_name,
        password_hash=encode_password(data.temporary_password) if data.temporary_password else None,
        must_change_password=True,
    )
    db.add(user)
    db.flush()
    assign(db, user, data, True)
    return save(db, request, actor, user)


@router.patch("/users/{uid}", name="user.update")
def edit(uid: UUID, data: UserPatch, request: Request, db: DB, actor: Admin):
    user = lookup(db, uid, request)
    before = snapshot(account_details(db, [user])[0])
    if data.role and data.role != user.role:
        preserve_admin(db, user)
        user.role = data.role
        # A role-only edit must never revive dormant grants on promotion.
        if data.model_ids is None and "employee" in (user.role, before["role"]):
            data.model_ids = [mid for mid in before["model_ids"] if role_allows(user, mid)]
        audit(
            db,
            request,
            "user.role",
            actor,
            "user",
            uid,
            before={"role": before["role"]},
            after={"role": user.role},
        )
    if data.display_name:
        user.display_name = data.display_name
    if data.model_ids is not None and sorted(data.model_ids) != before["model_ids"]:
        audit(
            db,
            request,
            "user.permissions",
            actor,
            "user",
            uid,
            before={"model_ids": before["model_ids"]},
            after={"model_ids": sorted(data.model_ids)},
        )
    assign(db, user, data)
    return save(db, request, actor, user, before)


@router.post("/users/{uid}/disable", name="user.disable")
@router.post("/users/{uid}/enable", name="user.enable")
def status(uid: UUID, request: Request, db: DB, actor: Admin):
    user = lookup(db, uid, request)
    disable = request.scope["route"].name == "user.disable"
    if bool(user.disabled_at) == disable:
        raise Problem(409, "state_conflict", "账号已处于此状态")
    before = snapshot(account_details(db, [user])[0])
    count = 0
    if disable:
        preserve_admin(db, user)
        at = now()
        user.disabled_at = at
        revoke(db, uid)
        count = db.execute(
            update(ApiKey)
            .where(ApiKey.user_id == uid, *usable_keys(at))
            .values(frozen_at=at, version=ApiKey.version + 1)
        ).rowcount
    else:
        user.disabled_at = None
    return save(db, request, actor, user, before, count)


@router.post("/users/{uid}/reset-password", name="user.reset_password")
def reset(uid: UUID, data: ResetPassword, request: Request, db: DB, actor: Admin):
    user = lookup(db, uid, request)
    before = snapshot(account_details(db, [user])[0])
    user.password_hash = encode_password(data.temporary_password)
    user.must_change_password = True
    revoke(db, uid)
    return save(db, request, actor, user, before)


@router.get("/models")
def models(db: DB):
    from .monitoring import cards

    rows = cards(db)
    return result_page(rows, 1, 20, len(rows))


@router.get("/dashboard")
def dashboard(db: DB):
    from .monitoring import overview

    rows = db.execute(
        select(
            User.role,
            func.count(),
            func.count(User.disabled_at),
            func.count().filter(User.must_change_password, User.disabled_at.is_(None)),
        )
        .where(*PERSON)
        .group_by(User.role)
    ).all()
    return {
        **overview(db),
        "total": sum(r[1] for r in rows),
        "disabled": sum(r[2] for r in rows),
        "pending": sum(r[3] for r in rows),
        "roles": {r[0]: r[1] for r in rows},
        "updated_at": now(),
    }


def settings_view(obj):
    return {key: getattr(obj, key) for key in SettingsPatch.model_fields} | {"version": obj.version}


@router.get("/settings")
def settings(db: DB):
    return settings_view(db.get(SystemSettings, 1))


@router.patch("/settings", name="settings.update")
def update_settings(data: SettingsPatch, request: Request, db: DB, actor: Admin):
    row = db.get(SystemSettings, 1, with_for_update=True, populate_existing=True)
    match_version(request, row.version)
    before = settings_view(row)
    changes = data.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(row, key, value)
    if (
        row.gpu_sample_interval_seconds not in (5, 10, 15, 30, 60)
        or row.default_daily_tokens > row.default_monthly_tokens
        or max(row.person_max_concurrency, row.service_max_concurrency) > row.global_max_concurrency
        or row.default_max_concurrency > row.person_max_concurrency
    ):
        raise Problem(
            422,
            "invalid_field",
            "请核对个人、分类与全局并发上限，日月额度和采样周期（5、10、15、30、60 秒）",
        )
    row.updated_by = actor.id
    row.version += 1
    after = settings_view(row)
    audit(db, request, "settings.update", actor, "settings", "1", before=before, after=after)
    db.commit()
    return after


@router.get("/audit-logs")
def events(
    db: DB,
    page: Page = 1,
    page_size: Size = 20,
    request_id: UUID | None = None,
    action: str = Query("", max_length=64),
    result: Literal["success", "failure"] | None = None,
    actor_id: UUID | None = None,
    target_id: str = Query("", max_length=128),
    start: Annotated[datetime | None, Query(alias="from")] = None,
    end: Annotated[datetime | None, Query(alias="to")] = None,
):
    filters = []
    for field, value in (
        (AuditLog.request_id, request_id),
        (AuditLog.action, action),
        (AuditLog.result, result),
        (AuditLog.actor_id, actor_id),
        (AuditLog.target_id, target_id),
    ):
        if value:
            filters.append(field == value)
    if any(d and d.tzinfo is None for d in (start, end)) or (start and end and start >= end):
        raise Problem(422, "invalid_field", "时间范围须带时区，结束时间应晚于开始时间")
    if start:
        filters.append(AuditLog.created_at >= start)
    if end:
        filters.append(AuditLog.created_at < end)
    total = db.scalar(select(func.count()).select_from(AuditLog).where(*filters))
    rows = db.execute(
        select(AuditLog, User.display_name)
        .outerjoin(User, AuditLog.actor_id == User.id)
        .where(*filters)
        .order_by(AuditLog.created_at.desc(), AuditLog.request_id.desc(), AuditLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    fields = (
        "id",
        "actor_id",
        "action",
        "target_type",
        "target_id",
        "created_at",
        "request_id",
        "result",
        "error_type",
        "before_data",
        "after_data",
    )
    items = [{k: getattr(row, k) for k in fields} | {"actor_name": name} for row, name in rows]
    return result_page(items, page, page_size, total)
