from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.db.models import AuditLog, User
from app.db.session import get_db

DB = Annotated[Session, Depends(get_db)]


def now() -> datetime:
    return datetime.now(UTC)


class Problem(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


def audit(
    db: Session,
    request: Request,
    action: str,
    actor: User | None,
    kind: str,
    target: UUID | str,
    *,
    before=None,
    after=None,
    error=None,
):
    # Only callers' explicit allowlisted state goes into the append-only log.
    db.add(
        AuditLog(
            actor_id=actor.id if actor else None,
            request_id=request.state.request_id,
            action=action,
            target_type=kind,
            target_id=str(target),
            before_data=before,
            after_data=after,
            result="failure" if error else "success",
            error_type=error,
        )
    )


def match_version(request: Request, version: int):
    header = request.headers.get("if-match")
    if not header:
        raise Problem(428, "version_required", "请先读取当前版本")
    if header not in {str(version), f'"{version}"'}:
        raise Problem(412, "version_conflict", "数据已更新，请刷新后重试")
