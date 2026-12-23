"""An application has no user identity, sessions, grants or keys until approval."""

from typing import Literal
from uuid import UUID

from fastapi import Query, Request
from pydantic import Field, field_validator
from sqlalchemy import func, or_, select, text

from app.core.security import attempts, digest, hasher, verify_password
from app.db.models import Registration as R
from app.db.models import User

from . import admin, auth
from .schemas import Body, DisplayName, Password, Username, UserPatch
from .shared import DB, Problem, audit, now


class Application(Body):
    username: Username
    display_name: DisplayName
    employee_no: Username | None = None
    password: Password
    confirm_password: Password

    @field_validator("employee_no", mode="before")
    @classmethod
    def normalize(cls, v):
        if isinstance(v, str):
            return v.strip().upper() or None
        return v


class Decision(Body):
    ids: list[UUID] = Field(min_length=1, max_length=50)
    decision: Literal["approved", "rejected"]
    reason: str | None = Field(None, max_length=240)


def serialize(db):
    # Same transaction lock for application, review, manual create and CSV commit.
    db.execute(text("SELECT pg_advisory_xact_lock(723305, hashtext(current_schema()))"))


def reserve_names(db, names):
    serialize(db)
    if db.scalar(select(R.id).where(R.username.in_(names), R.password_hash.is_not(None)).limit(1)):
        raise Problem(409, "reserved", "用户名已有注册申请，请在注册审批中处理")


@auth.router.post("/auth/register", status_code=201)
def register(data: Application, request: Request, db: DB):
    name = data.username.lower()
    ip = request.client.host if request.client else "local"
    if not attempts.allow(digest("apply-ip:" + ip), 30) or not attempts.allow(
        digest("apply-user:" + name), 5
    ):
        raise Problem(429, "registration_limit", "申请过于频繁，请稍后再试")
    raw = data.password.get_secret_value()
    if not raw.strip() or data.password != data.confirm_password:
        raise Problem(422, "invalid_password", "密码不能为空，且两次输入必须一致")
    serialize(db)
    conflict = Problem(
        409, "registration_conflict", "用户名或工号不可用，请核对信息。已申请者可登录查看进度。"
    )
    conditions = [User.username == name]
    if data.employee_no:
        conditions.append(User.employee_no == data.employee_no)
        if db.scalar(select(R.id).where(R.employee_no == data.employee_no, R.status == "pending")):
            raise conflict
    if db.scalar(select(User.id).where(or_(*conditions)).limit(1)):
        raise conflict
    old = db.scalar(
        select(R).where(R.username == name, R.password_hash.is_not(None)).with_for_update()
    )
    if old:
        if old.status != "rejected" or not verify_password(old.password_hash, raw):
            raise conflict
        old.password_hash = None
        db.flush()
    item = R(
        username=name,
        display_name=data.display_name,
        employee_no=data.employee_no,
        password_hash=hasher.hash(raw),
    )
    db.add(item)
    db.flush()
    audit(db, request, "registration.submit", None, "registration", item.id)
    db.commit()
    return {"status": "pending"}


@admin.router.get("/registrations")
def registrations(
    db: DB,
    page: admin.Page = 1,
    page_size: admin.Size = 10,
    q: str = Query("", max_length=128),
    status: Literal["pending", "approved", "rejected"] | None = None,
):
    terms = []
    if status:
        terms.append(R.status == status)
    if q.strip():
        terms.append(
            or_(
                *(
                    c.icontains(q.strip(), autoescape=True)
                    for c in (R.username, R.display_name, R.employee_no)
                )
            )
        )
    total = db.scalar(select(func.count()).select_from(R).where(*terms))
    count = db.scalar(select(func.count()).select_from(R).where(R.status == "pending"))
    rows = db.execute(
        select(
            R.id,
            R.username,
            R.display_name,
            R.employee_no,
            R.created_at,
            R.status,
            R.reason,
            R.decided_at,
            User.username.label("reviewer"),
        )
        .outerjoin(User, User.id == R.reviewer_id)
        .where(*terms)
        .order_by(R.created_at.desc(), R.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return admin.result_page([dict(row) for row in rows.mappings()], page, page_size, total) | {
        "pending": count
    }


@admin.router.post("/registrations/review", name="registration.review")
def review(data: Decision, request: Request, db: DB, actor: auth.Admin):
    ids = set(data.ids)
    reason = (data.reason or "").strip()
    approved = data.decision == "approved"
    if (not approved and (len(ids) != 1 or not reason)) or (approved and reason):
        raise Problem(422, "invalid_reason", "请逐项拒绝并填写原因")
    serialize(db)
    rows = db.scalars(select(R).where(R.id.in_(ids)).order_by(R.id).with_for_update()).all()
    if len(rows) != len(ids) or any(
        r.status not in ("pending", data.decision)
        or (r.status == "rejected" and r.reason != reason)
        for r in rows
    ):
        raise Problem(409, "review_conflict", "申请不存在或已被其他管理员处理，请刷新列表")
    count = 0
    for row in rows:
        if row.status != "pending":
            continue
        if approved:
            user = User(
                username=row.username,
                display_name=row.display_name,
                employee_no=row.employee_no,
                role="employee",
                password_hash=row.password_hash,
            )
            db.add(user)
            db.flush()
            admin.assign(db, user, UserPatch(model_ids=["qwen3.8-27b"]), True)
            row.user_id = user.id
            row.password_hash = None
        else:
            row.reason = reason
        row.status = data.decision
        row.decided_at = now()
        row.reviewer_id = actor.id
        audit(
            db,
            request,
            "registration." + data.decision,
            actor,
            "registration",
            row.id,
            after={"status": row.status, "user_id": str(row.user_id) if approved else None},
        )
        count += 1
    db.commit()
    return {"changed": count}
