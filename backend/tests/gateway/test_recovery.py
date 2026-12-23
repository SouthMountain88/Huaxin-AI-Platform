from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.control.shared import now
from app.core.config import get_settings
from app.db.models import ApiRequestLog as Log
from app.db.models import UsageDaily
from app.gateway import admission, ledger
from app.gateway.lease import Lease
from app.gateway.meter import Counter, Meter, tokens
from app.gateway.mock import controls

from .support import BODY, CHAT, EMBED, LLM, RERANK, SORT, VEC
from .test_budget import wait_for
from .test_protocol import record


def db_fault():
    return OperationalError("local fixture", {}, RuntimeError("private-detail"))


def pending(engine, uid, kid, at):
    with Session(engine) as s, s.begin():
        row = Log(
            user_id=uid,
            api_key_id=kid,
            channel="api_key",
            model_id=LLM,
            endpoint=CHAT,
            created_at=at,
            status="in_progress",
            reserved_tokens=99,
            user_version=1,
            settings_version=1,
            key_version=1,
            model_version=1,
        )
        s.add(row)
        s.flush()
        return row.request_id


def test_meter_boundaries():
    assert tokens("abthAI") == 3 and tokens("华a") == 4
    counter = Counter()
    for chunk in ("华a", "bt", "hA", "I"):
        counter.add(chunk)
    assert counter.count == 6
    m = Meter("llm")
    m.usage({"prompt_tokens": 42})
    v = m.values(False)
    assert v["input_source"] == "actual" and v["input_tokens"] == 42
    assert (
        v["token_source"] == "unknown" and v["total_tokens"] is None and v["output_tokens"] is None
    )
    m.usage({"prompt_tokens": 4, "completion_tokens": 3})
    assert m.values(True)["total_tokens"] == 7
    m.usage({"total_tokens": 8})
    m.usage({"total_tokens": True})
    assert m.values(True)["total_tokens"] == 8
    assert m.values(True)["input_source"] == "unknown"


def test_fallback_and_native(inference, monkeypatch):
    c, db, uid, _kid, h = inference
    controls.mode = "missing"
    r = c.post(CHAT, headers=h, json=BODY)
    assert "usage" not in r.json()
    row = record(db, r)
    assert (row.total_tokens, row.token_source) == (8, "estimated")
    r = c.post(
        CHAT,
        headers=h,
        json=BODY
        | {
            "stream": True,
            "stream_options": {"include_usage": False},
            "chat_template_kwargs": {"enable_thinking": True},
        },
    )
    row = record(db, r)
    assert "reasoning_content" in r.text and "usage" not in r.text and row.total_tokens == 9
    assert row.token_source == "estimated"
    r = c.post(SORT, json=RERANK, headers=h)
    row = record(db, r)
    assert (row.query_tokens, row.document_tokens, row.total_tokens) == (6, 6, 12)
    assert row.token_source == "estimated" and row.scored_document_count == 3
    controls.mode = "unreported"
    assert record(db, c.post(SORT, json=RERANK, headers=h)).scored_document_count is None
    controls.mode = "invalid"
    assert record(db, c.post(CHAT, json=BODY, headers=h)).token_source == "estimated"
    monkeypatch.setattr(get_settings(), "mock_estimates", False)
    controls.mode = "partial"
    row = record(db, c.post(CHAT, json=BODY, headers=h))
    assert row.input_tokens == 4 and row.total_tokens is None and row.token_source == "unknown"
    with Session(db) as s:
        bucket = s.scalar(
            select(UsageDaily).where(
                UsageDaily.user_id == uid, UsageDaily.token_source == "unknown"
            )
        )
        assert (
            bucket.total_tokens is None
            and bucket.input_actual_tokens == 4
            and bucket.output_unknown_count == 1
        )


def test_pause_trial_singleton_and_recovery(inference, monkeypatch):
    c, db, uid, _kid, h = inference
    monkeypatch.setattr(get_settings(), "mock_estimates", False)
    controls.mode = "missing"

    def run():
        return c.post(CHAT, headers=h, json=BODY)

    def expire():
        with Session(db) as s, s.begin():
            state = ledger.guard(s, uid, LLM)
            assert state.action == "meter.pause"
            state.created_at = now() - timedelta(seconds=301)

    for _ in range(3):
        assert record(db, run()).token_source == "unknown"
    denied = run()
    assert denied.status_code == 429 and 290 <= int(denied.headers["retry-after"]) <= 301
    assert denied.json()["error"]["code"] == "metering_unavailable"
    expire()
    controls.gate = Event()
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(run) for _ in range(2)]
        try:
            wait_for(lambda: any(f.done() for f in futures))
            assert next(f.result() for f in futures if f.done()).status_code == 429
            assert controls.active <= 1
        finally:
            controls.gate.set()
        assert sorted(f.result().status_code for f in futures) == [200, 429]
    assert run().status_code == 429
    expire()
    controls.mode = "normal"
    assert run().status_code == 200
    with Session(db) as s:
        assert ledger.guard(s, uid, LLM).action == "meter.reset"
    assert run().status_code == 200


def test_disconnect_and_abnormal_end(inference):
    c, db, _uid, _kid, h = inference
    controls.delay = 2
    with c.stream("POST", CHAT, json=BODY | {"stream": True}, headers=h) as r:
        lines = r.iter_lines()
        next(line for line in lines if "华" in line)
    wait_for(lambda: controls.open == 0 and record(db, r).status == "disconnected")
    assert (
        record(db, r).total_tokens is None and c.get("/internal/concurrency").json()["global"] == 0
    )
    controls.delay = 0.01
    for mode in ("break", "error_stream"):
        controls.mode = mode
        r = c.post(CHAT, headers=h, json=BODY | {"stream": True})
        assert "[DONE]" not in r.text and "hidden" not in r.text
        assert record(db, r).status == "failed"
    assert c.get("/internal/concurrency").json()["global"] == 0


def test_timeout_is_local(inference, lab, monkeypatch):
    c, db, _uid, _kid, h = inference
    _, rt = lab
    old = rt.by_path[CHAT]
    monkeypatch.setitem(rt.by_path, CHAT, old.model_copy(update={"total_timeout_seconds": 0.05}))
    controls.mode = "delay"
    controls.delay = 0.45
    response = c.post(CHAT, json=BODY, headers=h)
    assert response.status_code == 504 and record(db, response).status == "timeout"
    assert c.get("/internal/concurrency").json()["global"] == 0
    controls.mode = "normal"
    assert c.post(VEC, json=EMBED, headers=h).status_code == 200


def test_idempotent_and_cross_month(inference, monkeypatch):
    _, db, uid, kid, _ = inference
    at = datetime(2026, 1, 31, 15, 59, 59, tzinfo=UTC)
    rid = pending(db, uid, kid, at)
    outcome = Meter("llm", actual={"total": 17}).values(True) | {
        "status": "succeeded",
        "finished_at": at + timedelta(seconds=20),
    }
    original = ledger.aggregate

    def fault(*args):
        raise db_fault()

    monkeypatch.setattr(ledger, "aggregate", fault)
    with pytest.raises(OperationalError):
        ledger.finish(db, rid, outcome)
    with Session(db) as s:
        row = s.get(Log, rid)
        assert row.status == "in_progress" and row.reserved_tokens == 99
        assert not s.scalar(select(UsageDaily).where(UsageDaily.user_id == uid))
    monkeypatch.setattr(ledger, "aggregate", original)
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(lambda _: ledger.finish(db, rid, outcome), range(2))) == [
            False,
            True,
        ]
    with Session(db) as s:
        daily = s.scalar(select(UsageDaily).where(UsageDaily.user_id == uid))
        assert daily.usage_date.isoformat() == "2026-01-31" and daily.total_tokens == 17
        assert s.get(Log, rid).reserved_tokens is None


def test_uncertain_commit(inference, monkeypatch):
    c, db, uid, _kid, h = inference
    original = ledger.finish
    calls = []

    def missing_reply(*args):
        result = original(*args)
        calls.append(result)
        raise db_fault()

    monkeypatch.setattr(ledger, "finish", missing_reply)
    before = controls.calls
    assert c.post(CHAT, json=BODY, headers=h).status_code == 200
    assert calls == [True] and controls.calls == before + 1
    monkeypatch.setattr(ledger, "finish", original)
    register = admission.register

    def no_ack(*args):
        register(*args)
        raise db_fault()

    monkeypatch.setattr(admission, "register", no_ack)
    result = c.post(CHAT, json=BODY, headers=h)
    assert result.status_code == 503 and controls.calls == before + 1
    assert record(db, result).error_type == "admission_unconfirmed"

    def db_down(*_):
        raise db_fault()

    monkeypatch.setattr(admission, "register", db_down)
    assert c.post(CHAT, json=BODY, headers=h).status_code == 503
    assert c.get("/internal/concurrency").json()["global"] == 0
    assert controls.calls == before + 1
    with Session(db) as s:
        assert (
            s.scalar(select(func.sum(UsageDaily.request_count)).where(UsageDaily.user_id == uid))
            == 2
        )


def test_pending_retried_without_inference(inference, lab, monkeypatch):
    c, db, _uid, _kid, h = inference
    original = ledger.aggregate
    before = controls.calls

    def broken(*args):
        raise db_fault()

    monkeypatch.setattr(ledger, "aggregate", broken)
    r = c.post(CHAT, json=BODY, headers=h)
    assert r.status_code == 200 and record(db, r).status == "in_progress"
    assert c.get("/internal/ready").status_code == 503
    monkeypatch.setattr(ledger, "aggregate", original)
    wait_for(lambda: c.get("/internal/ready").status_code == 200)
    assert record(db, r).status == "succeeded" and controls.calls == before + 1


def test_competing_instance(lab):
    engine, rt = lab
    other = Lease(engine)
    with pytest.raises(RuntimeError, match="already active"):
        other.start()
    assert rt.lease.check() and not other.valid
