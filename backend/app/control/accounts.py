"""Read account grants and limits in batches. No Key material is selected."""

from collections import defaultdict

from sqlalchemy import func, select

from app.db.models import ApiKey, QuotaPolicy, SystemSettings, UserModelPermission

from .schemas import Quota
from .shared import now


def role_allows(user, model_id):
    if user.account_type == "service":
        return user.role is None
    return user.role in ("developer", "admin") or (
        user.role == "employee" and model_id == "qwen3.8-27b"
    )


def usable_keys(at):
    return (
        ApiKey.deleted_at.is_(None),
        ApiKey.frozen_at.is_(None),
        ApiKey.disabled_at.is_(None),
        ApiKey.expires_at > at,
    )


def account_view(user):
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "employee_no": user.employee_no,
        "role": user.role,
        "account_type": user.account_type,
        "must_change_password": user.must_change_password,
        "version": user.version,
    }


def account_details(db, users):
    if not users:
        return []
    ids = [user.id for user in users]
    grants = defaultdict(list)
    for uid, model in db.execute(
        select(UserModelPermission.user_id, UserModelPermission.model_id)
        .where(UserModelPermission.user_id.in_(ids))
        .order_by(UserModelPermission.model_id)
    ):
        grants[uid].append(model)
    defaults = db.get(SystemSettings, 1)
    policies = {
        p.user_id: p for p in db.scalars(select(QuotaPolicy).where(QuotaPolicy.user_id.in_(ids)))
    }
    counts = dict(
        db.execute(
            select(ApiKey.user_id, func.count())
            .where(ApiKey.user_id.in_(ids), *usable_keys(now()))
            .group_by(ApiKey.user_id)
        ).all()
    )
    from app.db.models import AuditLog
    from app.db.models import UsageDaily as D
    from app.gateway.ledger import SH

    day = now().astimezone(SH).date()
    usage = {
        r[0]: r[1:]
        for r in db.execute(
            select(
                D.user_id,
                func.sum(D.total_tokens).filter(D.usage_date == day),
                func.sum(D.total_tokens).filter(D.usage_date.between(day.replace(day=1), day)),
                func.max(D.last_request_at),
            )
            .where(D.user_id.in_(ids))
            .group_by(D.user_id)
        )
    }
    login = dict(
        db.execute(
            select(AuditLog.actor_id, func.max(AuditLog.created_at))
            .where(
                AuditLog.actor_id.in_(ids), AuditLog.action == "login", AuditLog.result == "success"
            )
            .group_by(AuditLog.actor_id)
        ).all()
    )
    items = []
    for user in users:
        policy = policies.get(user.id)
        quota = {key: getattr(policy, key, None) for key in Quota.model_fields}
        effective = {
            key: v if v is not None else getattr(defaults, "default_" + key)
            for key, v in quota.items()
        }
        today, month, recent = usage.get(user.id, (None, None, None))
        items.append(
            dict(
                **account_view(user),
                today_tokens=str(today) if today is not None else None,
                month_tokens=str(month) if month is not None else None,
                last_call=recent,
                last_login=login.get(user.id),
                model_ids=[mid for mid in grants[user.id] if role_allows(user, mid)],
                quota=quota,
                effective_quota=effective,
                active_key_count=counts.get(user.id, 0),
                disabled_at=user.disabled_at,
                created_at=user.created_at,
                updated_at=user.updated_at,
            )
        )
    return items
