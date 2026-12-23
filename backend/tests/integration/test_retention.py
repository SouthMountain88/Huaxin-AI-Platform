import hashlib
import json
from datetime import timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import retention
from app.control.shared import now
from app.db.models import AuditLog, HostMetric, UsageDaily
from app.gateway import ledger
from app.gateway.meter import Meter
from app.monitor import hardware, history
from tests.gateway.support import seed
from tests.gateway.test_recovery import pending
from tests.isolation import isolated


def test_log_release_needs_archive_preserves_hold_and_daily():
    at = now() - timedelta(days=190)
    with isolated() as engine:
        uid, kid, *_ = seed(engine)
        ids = [
            pending(engine, uid, kid, at if i != 3 else now() - timedelta(minutes=2))
            for i in range(5)
        ]
        for i in [0, 1, 3, 4]:
            meter = Meter("llm")
            if i != 1:
                meter.usage({"total_tokens": 17})
            assert ledger.finish(
                engine,
                ids[i],
                meter.values(True)
                | {
                    "status": "succeeded",
                    "finished_at": at + timedelta(seconds=1) if i != 3 else now(),
                    "latency_ms": 1000,
                    "status_code": 200,
                },
            )
        assert retention.job(engine, execute=True, days=180)["deleted"] == 0
        with Session(engine) as db:
            entries = {
                str(row.request_id): retention.fingerprint(row)
                for row in db.scalars(select(retention.Log))
            }
        entries[str(ids[4])] = "outdated"
        raw = json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()
        evidence = {
            "rows": entries,
            "count": 5,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "archive_ref": "fixture",
            "archive_verified": True,
            "restore_verified": True,
            "release_approved": True,
        }
        with pytest.raises(ValueError):
            retention.job(
                engine, execute=True, days=180, manifest=evidence | {"restore_verified": False}
            )
        info = retention.job(engine, manifest=evidence)["tables"]["api_request_logs"]
        assert info["eligible"] == 1 and info["before_archive_check"] == 2
        assert retention.job(engine, execute=True, days=180, manifest=evidence)["deleted"] == 1
        with Session(engine) as db:
            assert set(db.scalars(select(retention.Log.request_id))) == set(ids[1:])
            assert db.scalar(select(func.sum(UsageDaily.request_count))) == 4
            assert db.scalar(select(func.sum(UsageDaily.total_tokens))) == 51
            assert (
                db.scalar(
                    select(func.count())
                    .select_from(AuditLog)
                    .where(AuditLog.action == "cleanup.run", AuditLog.result == "failure")
                )
                == 1
            )


def test_second_batch_fails_rolls_back_and_resumes(monkeypatch):
    original = retention.event

    def interrupt(s, rid, action, info, *args):
        if action == "cleanup.batch" and info["batch"] == 2:
            raise RuntimeError("fixture")
        original(s, rid, action, info, *args)

    with isolated() as e:
        host, _ = hardware.simulated(0)
        t = now().replace(second=0, microsecond=0)
        history.commit(e, {(t - timedelta(days=i), None): [host] for i in (92, 93, 94)})
        monkeypatch.setattr(retention, "event", interrupt)
        with pytest.raises(RuntimeError):
            retention.job(e, execute=True, days=180, size=1)
        with Session(e) as s:
            assert s.scalar(select(func.count()).select_from(HostMetric)) == 2
        monkeypatch.setattr(retention, "event", original)
        assert retention.job(e, execute=True, days=180)["deleted"] == 2
