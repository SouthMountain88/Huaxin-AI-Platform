"""Dedicated temporary schema for control, mock, gateway and collector browser tests."""

import os
import sys
from contextlib import ExitStack
from datetime import timedelta
from pathlib import Path
from threading import Thread

import uvicorn
from sqlalchemy.orm import Session

os.environ["HX_ENV"] = "test"
os.environ["HX_MONITOR_MODE"] = "mock"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.control.shared import now
from app.core.security import hasher
from app.db.models import ApiRequestLog, GpuMetric, QuotaPolicy, User, UserModelPermission
from app.db.session import get_db
from app.gateway import ledger, main, mock
from app.main import app
from app.monitor import hardware, history, service
from tests.gateway.support import EMB, LLM, RANK, add_key, server
from tests.isolation import isolated


def seed(db):
    password = hasher.hash(os.environ["HX_BROWSER_INITIAL"])
    at = now().replace(second=0, microsecond=0)
    with Session(db) as s, s.begin():
        # Office downloads create a genuine chat ledger row. Keep that user's daily usage separate.
        pilot = os.environ.get("HX_BROWSER_SUFFIX") == "v11"
        for account in ("office",) if pilot else ("admin", "developer", "employee", "office"):
            role = "employee" if account == "office" else account
            user = User(
                username=account + "_" + os.environ["HX_BROWSER_SUFFIX"],
                display_name="测试管理员"
                if role == "admin"
                else ("开发测试" if role == "developer" else "测试员工"),
                role=role,
                must_change_password=role == "admin",
                password_hash=password,
            )
            s.add(user)
            s.flush()
            s.add(QuotaPolicy(user_id=user.id))
            if role != "admin":
                for mid in [LLM] if role == "employee" else [LLM, EMB]:
                    s.add(UserModelPermission(user_id=user.id, model_id=mid))
        if pilot:
            return
        for i, name in enumerate(["陈晓宁", "刘晨", "苏婷", "周衡", "韩志远", "李思语"]):
            models = [LLM, EMB, RANK]
            user = User(
                username="demo" + str(300 + i),
                display_name=name,
                role="employee" if i else "admin",
                password_hash=password if not i else None,
                must_change_password=bool(i),
            )
            s.add(user)
            s.flush()
            s.add_all(UserModelPermission(user_id=user.id, model_id=mid) for mid in models)
            kid, _ = add_key(s, user.id, models)
            from app.db.models import ApiKey

            s.get(ApiKey, kid).name = [
                "集成验证",
                "研发助手",
                "工程分析",
                "语义检索",
                "文档测试",
                "内部实验",
            ][i]
            for j in range(42):
                kind = (j + i) % 3
                model = models[kind]
                n = 70 + (j * 77 + i * 55) % 513
                when = at - timedelta(hours=(j * 5 + i) % (24 if j < 20 else 160), minutes=i + 1)
                source = "unknown" if j == 11 else "estimated" if j % 7 == 0 else "actual"
                status = "timeout" if j == 11 else "succeeded"
                values = {}
                if kind != 2:
                    values.update(
                        input_source=source, input_tokens=None if source == "unknown" else n
                    )
                if kind == 1:
                    values.update(vector_count=2)
                if kind == 2:
                    values.update(
                        scored_document_count=2, query_source="unknown", document_source="unknown"
                    )
                if kind == 0 and source != "unknown":
                    values.update(
                        input_tokens=n - 37, output_source=source, output_tokens=37, ttft_ms=36
                    )
                row = ApiRequestLog(
                    user_id=user.id,
                    api_key_id=kid if j % 5 else None,
                    channel="api_key" if j % 5 else "playground",
                    model_id=model,
                    model_name=model,
                    endpoint=["/v1/chat/completions", "/v1/embeddings", "/v1/rerank"][kind],
                    created_at=when,
                    finished_at=when + timedelta(milliseconds=n),
                    status=status,
                    status_code=200 if status == "succeeded" else 504,
                    latency_ms=n,
                    total_tokens=n if source != "unknown" else None,
                    token_source=source,
                    user_version=1,
                    key_version=1 if j % 5 else None,
                    settings_version=1,
                    model_version=1,
                    **values,
                )
                s.add(row)
                ledger.aggregate(s, row)
        buckets = []
        for i in range(1, 145):
            minute = at - timedelta(minutes=i * 10)
            _, cards = hardware.simulated(i * 6)
            buckets.extend(history.aggregate([c], minute, True) for c in cards)
        s.execute(GpuMetric.__table__.insert(), buckets)


def serve():
    with isolated() as engine, ExitStack() as stack:
        seed(engine)

        def test_db():
            with Session(engine, expire_on_commit=False) as s:
                yield s

        app.dependency_overrides[get_db] = test_db
        stack.callback(app.dependency_overrides.clear)
        stack.enter_context(server(mock.app, 18210))
        stack.enter_context(server(main.build(engine), 18280))
        stack.enter_context(
            server(service.build(service.Collector("mock", engine, "/")), service.PORT)
        )
        control = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=18282,
                proxy_headers=False,
                access_log=False,
                log_level="warning",
                headers=[("X-HX-Fixture", os.environ["HX_BROWSER_SUFFIX"])],
            )
        )

        def watch():
            sys.stdin.buffer.read(1)
            control.should_exit = True

        Thread(target=watch, daemon=True).start()
        control.run()


if __name__ == "__main__":
    serve()
