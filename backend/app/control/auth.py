import os
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select, update

from app.core.config import get_settings
from app.core.security import attempts, csrf_for, digest, hasher, verify_password
from app.db.models import Registration, User, UserSession

from .accounts import account_details, account_view
from .schemas import ChangePassword, Login
from .shared import DB, Problem, audit, now

COOKIE = "hx_p5_session" if os.environ.get("HX_ENV") == "phase5_real" else "hx_p1_session"
router = APIRouter()


@dataclass
class Identity:
    user: User
    session: UserSession
    csrf: str


def revoke(db, uid):
    db.execute(
        update(UserSession)
        .where(UserSession.user_id == uid, UserSession.revoked_at.is_(None))
        .values(revoked_at=now())
    )


def session_view(identity: Identity):
    return {
        "workspaces": ["admin", "personal"] if identity.user.role == "admin" else ["personal"],
        "user": account_view(identity.user),
        "csrf_token": identity.csrf,
        "expires_at": identity.session.expires_at,
    }


def require_session(request: Request, db: DB) -> Identity:
    raw = request.cookies.get(COOKIE, "")
    if not raw:
        raise Problem(401, "session_expired", "请重新登录")
    result = db.execute(
        select(UserSession, User)
        .join(User)
        .where(
            UserSession.token_digest == digest(raw),
            UserSession.revoked_at.is_(None),
            User.disabled_at.is_(None),
            User.deleted_at.is_(None),
            User.account_type == "person",
        )
    ).first()
    at = now()
    if (
        not result
        or result[0].expires_at <= at
        or (
            result[0].expires_at - result[0].created_at <= timedelta(days=1)
            and result[0].last_seen_at <= at - timedelta(minutes=get_settings().idle_minutes)
        )
    ):
        raise Problem(401, "session_expired", "会话已失效，请重新登录")
    sess, user = result
    request.state.actor_id = user.id
    if request.method not in {"GET", "HEAD"} and not secrets.compare_digest(
        digest(request.headers.get("X-CSRF-Token", "")), sess.csrf_digest
    ):
        raise Problem(403, "csrf_failed", "安全校验失败，请刷新页面")
    if (at - sess.last_seen_at).total_seconds() >= 30:
        sess.last_seen_at = at
        db.commit()
    return Identity(user, sess, csrf_for(raw))


LoggedIn = Annotated[Identity, Depends(require_session)]


def require_active(identity: LoggedIn) -> User:
    if identity.user.must_change_password:
        raise Problem(403, "password_change_required", "请先修改初始密码")
    return identity.user


Active = Annotated[User, Depends(require_active)]


def require_admin(user: Active) -> User:
    if user.role != "admin":
        raise Problem(403, "forbidden", "仅管理员可执行此操作")
    return user


Admin = Annotated[User, Depends(require_admin)]


@router.post("/auth/login")
def login(data: Login, request: Request, response: Response, db: DB):
    cfg = get_settings()
    name = data.username.strip().lower()
    key = digest("user:" + name)
    client = digest("ip:" + str(request.client.host if request.client else "local"))
    if not attempts.allow(client, max(60, cfg.login_attempts * 10)) or not attempts.allow(
        key, cfg.login_attempts
    ):
        audit(db, request, "login", None, "session", "anonymous", error="rate_limit")
        db.commit()
        raise Problem(429, "rate_limit", "尝试次数过多，请稍后再试")
    user = db.scalar(
        select(User).where(User.username == name, User.account_type == "person").with_for_update()
    )
    application = (
        None
        if user
        else db.scalar(
            select(Registration).where(
                Registration.username == name, Registration.password_hash.is_not(None)
            )
        )
    )
    valid = verify_password(
        user.password_hash if user else application.password_hash if application else None,
        data.password.get_secret_value(),
    )
    if valid and application:
        audit(db, request, "login", None, "registration", application.id, error="not_approved")
        db.commit()
        if application.status == "pending":
            raise Problem(403, "registration_pending", "申请待审批，请等待管理员审核。")
        raise Problem(
            403,
            "registration_rejected",
            "申请已拒绝：" + application.reason + "。请使用原用户名和密码重新申请。",
        )
    if not valid or user is None or user.disabled_at or user.deleted_at:
        audit(
            db,
            request,
            "login",
            user,
            "session",
            user.id if user else "anonymous",
            error="invalid_credentials",
        )
        db.commit()
        raise Problem(401, "invalid_credentials", "账号或密码无效")
    attempts.reset(key)
    old = request.cookies.get(COOKIE)
    if old:
        db.execute(
            update(UserSession)
            .where(UserSession.token_digest == digest(old), UserSession.revoked_at.is_(None))
            .values(revoked_at=now())
        )
    raw = secrets.token_urlsafe(32)
    csrf = csrf_for(raw)
    lifetime = 168 if cfg.cookie_secure else cfg.session_hours
    sess = UserSession(
        user_id=user.id,
        token_digest=digest(raw),
        csrf_digest=digest(csrf),
        expires_at=now() + timedelta(hours=lifetime),
    )
    db.add(sess)
    audit(db, request, "login", user, "user", user.id)
    db.commit()
    response.set_cookie(
        COOKIE,
        raw,
        httponly=True,
        secure=cfg.cookie_secure,
        samesite="strict",
        path="/api/v1",
        max_age=lifetime * 3600,
    )
    return session_view(Identity(user, sess, csrf))


@router.get("/auth/session")
def session(identity: LoggedIn):
    return session_view(identity)


@router.post("/auth/logout", status_code=204)
def logout(identity: LoggedIn, db: DB, request: Request, response: Response):
    identity.session.revoked_at = now()
    audit(db, request, "logout", identity.user, "user", identity.user.id)
    db.commit()
    response.delete_cookie(
        COOKIE,
        path="/api/v1",
        httponly=True,
        samesite="strict",
        secure=get_settings().cookie_secure,
    )


@router.get("/me")
def me(user: Active, db: DB, request: Request):
    if request.query_params:
        raise Problem(422, "invalid_field", "本人信息接口不接受查询参数")
    return account_details(db, [user])[0]


@router.post("/me/password", status_code=204)
def change_password(
    data: ChangePassword, identity: LoggedIn, request: Request, response: Response, db: DB
):
    user = db.get(User, identity.user.id, with_for_update=True, populate_existing=True)
    current = data.old_password.get_secret_value()
    new = data.new_password.get_secret_value()
    if user.disabled_at or not verify_password(user.password_hash, current):
        audit(db, request, "password.change", user, "user", user.id, error="invalid_credentials")
        db.commit()
        raise Problem(400, "invalid_credentials", "原密码不正确")
    if new == current or not new.strip():
        audit(db, request, "password.change", user, "user", user.id, error="invalid_field")
        db.commit()
        raise Problem(422, "invalid_field", "新密码不能与原密码相同或全为空白")
    user.password_hash = hasher.hash(new)
    user.must_change_password = False
    user.version += 1
    revoke(db, user.id)
    audit(db, request, "password.change", user, "user", user.id)
    db.commit()
    response.delete_cookie(
        COOKIE,
        path="/api/v1",
        httponly=True,
        samesite="strict",
        secure=get_settings().cookie_secure,
    )
