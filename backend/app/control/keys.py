"""Key material exists only during issuance. All other views are explicitly projected."""

import re
import secrets
from datetime import timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import AwareDatetime, Field, StringConstraints, field_validator, model_validator
from sqlalchemy import delete, func, select

from app.core.security import digest
from app.db.models import (
    ApiKey,
    ApiKeyPermission,
    QuotaPolicy,
    SystemSettings,
    UsageDaily,
    User,
    UserModelPermission,
)

from .accounts import role_allows
from .admin import Page, Size, record_rejection, result_page
from .auth import Active, Admin, require_admin
from .schemas import Body, Quota
from .shared import DB, Problem, audit, match_version, now

me = APIRouter(prefix="/me/api-keys", dependencies=[Depends(record_rejection)])
admin = APIRouter(
    prefix="/admin/api-keys", dependencies=[Depends(record_rejection), Depends(require_admin)]
)
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
Models = Annotated[list[str], Field(min_length=1, max_length=3)]
Status = Literal["active", "expired", "frozen", "disabled", "deleted"]


class Issue(Body):
    name: Name
    model_ids: Models

    @field_validator("name")
    @classmethod
    def safe_label(cls, v):
        if "hx_" in v.lower() or "bearer " in v.lower():
            raise ValueError("credential-like label")
        return v


class Grant(Issue):
    user_id: UUID
    expires_at: AwareDatetime | None = None
    quota: Quota | None = None

    @model_validator(mode="after")
    def finite(self):
        if "expires_at" in self.model_fields_set and self.expires_at is None:
            raise ValueError("expiry is required")
        return self


class Change(Body):
    model_ids: Models | None = None
    expires_at: AwareDatetime | None = None
    quota: Quota | None = None

    @model_validator(mode="after")
    def valid(self):
        if not self.model_fields_set or any(
            getattr(self, k) is None for k in self.model_fields_set
        ):
            raise ValueError("empty update")
        return self


class Reason(Body):
    reason: Name

    @field_validator("reason")
    @classmethod
    def safe(cls, v):
        if re.search("hx_|bearer |[a-zA-Z0-9_-]{32,}", v, re.IGNORECASE):
            raise ValueError("credential-like reason")
        return v


def state(key, at):
    if key.deleted_at:
        return "deleted"
    if key.disabled_at:
        return "disabled"
    if key.expires_at <= at:
        return "expired"
    return "frozen" if key.frozen_at else "active"


def grants(db, uid, kid=None):
    models = select(UserModelPermission.model_id).where(UserModelPermission.user_id == uid)
    if kid:
        models = models.where(
            UserModelPermission.model_id.in_(
                select(ApiKeyPermission.model_id).where(ApiKeyPermission.api_key_id == kid)
            )
        )
    user = db.get(User, uid)
    return {mid for mid in db.scalars(models) if role_allows(user, mid)}


def policy(db, owner, defaults):
    row = db.scalar(select(QuotaPolicy).where(owner))
    raw = {k: getattr(row, k, None) for k in Quota.model_fields}
    return raw, {
        k: v if v is not None else getattr(defaults, "default_" + k) for k, v in raw.items()
    }


def apply(db, key, models, quota):
    if models is not None:
        if len(models) != len(set(models)) or not set(models) <= grants(db, key.user_id):
            raise Problem(422, "invalid_grant", "只能授权持有人获准的模型，不能重复")
        db.execute(delete(ApiKeyPermission).where(ApiKeyPermission.api_key_id == key.id))
        db.add_all(ApiKeyPermission(api_key_id=key.id, model_id=m) for m in models)
    if quota is not None:
        q = db.scalar(select(QuotaPolicy).where(QuotaPolicy.api_key_id == key.id))
        if q is None:
            q = QuotaPolicy(api_key_id=key.id)
            db.add(q)
        else:
            q.version += 1
        for field, v in quota.model_dump(exclude_unset=True).items():
            setattr(q, field, v)
    db.flush()


def view(db, key):
    row = {
        k: getattr(key, k)
        for k in (
            "id",
            "user_id",
            "name",
            "key_prefix",
            "created_at",
            "expires_at",
            "last_used_at",
            "frozen_at",
            "disabled_at",
            "deleted_at",
            "version",
        )
    }
    row["status"] = state(key, now())
    row["model_ids"] = sorted(
        db.scalars(select(ApiKeyPermission.model_id).where(ApiKeyPermission.api_key_id == key.id))
    )
    row["effective_model_ids"] = sorted(grants(db, key.user_id, key.id))
    defaults = db.get(SystemSettings, 1)
    row["quota"], limits = policy(db, QuotaPolicy.api_key_id == key.id, defaults)
    _, user_limits = policy(db, QuotaPolicy.user_id == key.user_id, defaults)
    row["effective_quota"] = limits
    row["user_quota"] = user_limits
    row["request_count"] = str(
        db.scalar(select(func.sum(UsageDaily.request_count)).where(UsageDaily.api_key_id == key.id))
        or 0
    )
    user = db.get(User, key.user_id)
    tokens = db.scalar(
        select(func.sum(UsageDaily.total_tokens)).where(UsageDaily.api_key_id == key.id)
    )
    row.update(
        owner=user.display_name,
        username=user.username,
        account_type=user.account_type,
        known_tokens=str(tokens) if tokens is not None else None,
    )
    return row


def snapshot(row):
    return {k: row[k] for k in ("status", "version", "model_ids", "quota")} | {
        "expires_at": row["expires_at"].isoformat()
    }


def owner(db, uid):
    user = db.scalar(
        select(User)
        .where(User.id == uid, User.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not user:
        raise Problem(404, "not_found", "账号不存在")
    return user


def create(db, request, actor, uid, data, expiry=None, quota=None):
    user = owner(db, uid)
    if user.disabled_at:
        raise Problem(409, "inactive_user", "账号已禁用")
    at = now()
    expiry = expiry or at + timedelta(days=db.get(SystemSettings, 1).default_key_ttl_days)
    if expiry <= at:
        raise Problem(422, "invalid_expiry", "到期时间须在未来")
    secret = "hx_" + secrets.token_urlsafe(32)
    key = ApiKey(
        name=data.name,
        user_id=user.id,
        key_prefix=secret[:11],
        key_digest=digest(secret),
        created_at=at,
        expires_at=expiry,
    )
    db.add(key)
    db.flush()
    apply(db, key, data.model_ids, quota or Quota())
    row = view(db, key)
    audit(db, request, "key.issue", actor, "api_key", key.id, after=snapshot(row))
    db.commit()
    return row | {"secret": secret}


@me.post("", status_code=201, name="key.issue")
def issue(data: Issue, actor: Active, db: DB, request: Request):
    return create(db, request, actor, actor.id, data)


@admin.post("", status_code=201, name="key.issue")
def grant(data: Grant, actor: Admin, db: DB, request: Request):
    return create(db, request, actor, data.user_id, data, data.expires_at, data.quota)


def personal(request):
    return request.url.path.startswith("/api/v1/me/")


@me.get("")
@admin.get("")
def listing(
    request: Request,
    db: DB,
    actor: Active,
    page: Page = 1,
    page_size: Size = 20,
    user_id: UUID | None = None,
    account_type: Literal["person", "service"] | None = None,
    model_id: str | None = None,
    status: Status | None = None,
    q: str = "",
):
    stmt = select(ApiKey).join(User)
    if personal(request):
        if user_id or account_type:
            raise Problem(422, "invalid_field", "不可指定身份")
        stmt = stmt.where(ApiKey.user_id == actor.id)
    if user_id:
        stmt = stmt.where(ApiKey.user_id == user_id)
    if account_type:
        stmt = stmt.where(User.account_type == account_type)
    if model_id:
        stmt = stmt.where(
            ApiKey.id.in_(
                select(ApiKeyPermission.api_key_id).where(ApiKeyPermission.model_id == model_id)
            )
        )
    if q:
        stmt = stmt.where(
            ApiKey.name.icontains(q, autoescape=True)
            | ApiKey.key_prefix.startswith(q, autoescape=True)
        )
    if status:
        at = now()
        from sqlalchemy import case

        stmt = stmt.where(
            case(
                (ApiKey.deleted_at.is_not(None), "deleted"),
                (ApiKey.disabled_at.is_not(None), "disabled"),
                (ApiKey.expires_at <= at, "expired"),
                (ApiKey.frozen_at.is_not(None), "frozen"),
                else_="active",
            )
            == status
        )
    count = db.scalar(select(func.count()).select_from(stmt.subquery()))
    keys = db.scalars(
        stmt.order_by(ApiKey.created_at.desc(), ApiKey.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return result_page([view(db, k) for k in keys], page, page_size, count)


def find(db, kid, actor, request, lock=False):
    stmt = select(ApiKey).where(ApiKey.id == kid)
    if personal(request):
        stmt = stmt.where(ApiKey.user_id == actor.id)
    uid = db.scalar(stmt.with_only_columns(ApiKey.user_id))
    if not uid:
        raise Problem(404, "not_found", "找不到此 Key")
    if lock:
        owner(db, uid)
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    key = db.scalar(stmt)
    if lock:
        match_version(request, key.version)
    return key


@me.get("/{kid}")
@admin.get("/{kid}")
def detail(kid: UUID, db: DB, actor: Active, request: Request):
    return view(db, find(db, kid, actor, request))


def mutate(kid, db, actor, request, change=None, reason=None):
    k = find(db, kid, actor, request, True)
    before = snapshot(view(db, k))
    action = request.scope["route"].name
    current = state(k, now())
    if action == "key.delete" and not k.deleted_at:
        k.deleted_at = now()
    elif action == "key.disable" and current in ("active", "frozen"):
        k.disabled_at = now()
    elif action == "key.unfreeze" and current == "frozen":
        if db.get(User, k.user_id).disabled_at or not grants(db, k.user_id, k.id):
            raise Problem(409, "invalid_grant", "持有人不可用或无有效模型权限")
        k.frozen_at = None
    elif action == "key.update" and current == "active":
        if change.expires_at:
            if change.expires_at <= now():
                raise Problem(422, "invalid_expiry", "到期时间须在未来")
            k.expires_at = change.expires_at
        apply(db, k, change.model_ids, change.quota)
    else:
        raise Problem(409, "state_conflict", "当前状态不允许该操作")
    k.version += 1
    db.flush()
    row = view(db, k)
    after = snapshot(row)
    if reason:
        after["reason"] = reason
    audit(db, request, action, actor, "api_key", kid, before=before, after=after)
    db.commit()
    return row


@me.post("/{kid}/disable", name="key.disable")
@admin.post("/{kid}/disable", name="key.disable")
@me.delete("/{kid}", name="key.delete")
@admin.delete("/{kid}", name="key.delete")
def terminate(kid: UUID, actor: Active, request: Request, db: DB):
    return mutate(kid, db, actor, request)


@admin.patch("/{kid}", name="key.update")
def edit(kid: UUID, data: Change, actor: Admin, request: Request, db: DB):
    return mutate(kid, db, actor, request, change=data)


@admin.post("/{kid}/unfreeze", name="key.unfreeze")
def unfreeze(kid: UUID, data: Reason, actor: Admin, request: Request, db: DB):
    return mutate(kid, db, actor, request, reason=data.reason)
