"""Local-only administration. Do not pass passwords on command lines."""

import argparse
import sys
from getpass import getpass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.control.schemas import UserCreate
from app.core.security import hasher
from app.db.models import AuditLog, QuotaPolicy, User
from app.db.session import get_engine


def bootstrap(username, display_name):
    password = getpass("临时密码（12–128 字符）: ")
    if not password.strip() or password != getpass("再次输入: "):
        raise SystemExit("密码为空或两次输入不一致")
    try:
        data = UserCreate(
            username=username, display_name=display_name, role="admin", temporary_password=password
        )
    except ValidationError:
        raise SystemExit("请检查账号、姓名和密码长度") from None
    with Session(get_engine()) as db, db.begin():
        db.execute(text("SELECT pg_advisory_xact_lock(723301)"))
        if db.scalar(select(User.id).where(User.role == "admin").limit(1)):
            raise SystemExit("该库已经存在管理员，拒绝重复引导。")
        user = User(
            username=data.username.lower(),
            display_name=data.display_name,
            role="admin",
            password_hash=hasher.hash(password),
            must_change_password=True,
        )
        db.add(user)
        db.flush()
        db.add(QuotaPolicy(user_id=user.id))
        db.add(
            AuditLog(
                actor_id=None,
                action="admin.bootstrap",
                target_type="user",
                target_id=str(user.id),
                result="success",
            )
        )
    print("管理员已创建，请登录并修改密码。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("serve")
    init = sub.add_parser("bootstrap")
    init.add_argument("username")
    init.add_argument("display_name")
    args = parser.parse_args()
    if args.action == "bootstrap":
        bootstrap(args.username, args.display_name)
    else:
        import uvicorn

        uvicorn.run(
            "app.main:app", host="127.0.0.1", port=18100, access_log=False, proxy_headers=False
        )
