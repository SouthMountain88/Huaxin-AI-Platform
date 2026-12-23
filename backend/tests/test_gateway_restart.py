"""Runs outside the gateway fixture so the previous owner has already released the port."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.control.shared import now
from app.db.models import ApiRequestLog as Log
from app.db.models import UsageDaily
from app.gateway.main import Runtime
from tests.gateway.support import seed
from tests.gateway.test_recovery import pending
from tests.isolation import isolated


def test_restart():
    with isolated() as db:
        uid, kid, *_ = seed(db)
        rid = pending(db, uid, kid, now())
        for _ in range(2):
            runtime = Runtime(db)
            try:
                runtime.initialize()
                assert runtime.lease.check()
                assert runtime.budget.summary()["global"] == 0
                assert len(runtime.budget.windows[uid]) == len(runtime.budget.windows[kid]) == 1
                with Session(db) as s:
                    row = s.get(Log, rid)
                    assert row.status == "disconnected" and row.error_type == "gateway_restart"
                    assert row.total_tokens is None and row.reserved_tokens is None
                    assert s.scalar(select(func.sum(UsageDaily.request_count))) == 1
                runtime.lease.conn.exec_driver_sql("SELECT pg_advisory_unlock_all()")
                assert not runtime.lease.check()
            finally:
                runtime.lease.close()


def test_restart_does_not_clear_unknown_guard_or_replay_trial():
    from datetime import timedelta

    import pytest

    from app.gateway import ledger
    from app.gateway.meter import Meter
    from app.gateway.protocol import Reject
    from tests.gateway.support import LLM

    with isolated() as engine:
        uid, kid, *_ = seed(engine)
        for _ in range(3):
            rid = pending(engine, uid, kid, now())
            ledger.finish(engine, rid, Meter("llm").values(False) | {"status": "failed"})
        with Session(engine) as s, s.begin():
            state = ledger.guard(s, uid, LLM)
            assert state.action == "meter.pause"
            state.created_at = now() - timedelta(seconds=301)
        # Simulate an abrupt stop after the one permitted trial has been registered.
        trial = pending(engine, uid, kid, now())
        with Session(engine) as s, s.begin():
            ledger.try_meter(s, s.get(Log, trial), now())
        rt = Runtime(engine)
        try:
            rt.initialize()
            with Session(engine) as s:
                assert ledger.guard(s, uid, LLM).action == "meter.pause"
                assert s.get(Log, trial).status == "disconnected"
                with pytest.raises(Reject) as denial:
                    ledger.try_meter(s, s.get(Log, trial), now())
                assert denial.value.status == 429
                assert s.scalar(select(func.sum(UsageDaily.request_count))) == 4
        finally:
            rt.lease.close()
