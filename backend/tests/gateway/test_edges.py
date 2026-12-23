"""Examples of the soft cap, receipt samples and authorization snapshots."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.control.shared import now
from app.db.models import ApiKey, QuotaPolicy, UsageDaily
from app.db.models import ApiRequestLog as Log
from app.gateway import ledger
from app.gateway.meter import Meter
from app.gateway.mock import controls

from .support import BODY, CHAT, LLM, add_key
from .test_access import login
from .test_budget import wait_for
from .test_protocol import record
from .test_recovery import pending


def test_exact_soft_cap_example(inference):
    c, engine, uid, kid, h = inference
    with Session(engine) as db, db.begin():
        db.add(QuotaPolicy(user_id=uid, daily_tokens=100))
        _, other = add_key(db, uid, [LLM])
    old = pending(engine, uid, kid, now())
    ledger.finish(
        engine,
        old,
        Meter("llm", actual={"total": 80}).values(True)
        | {"status": "succeeded", "finished_at": now()},
    )
    # Two special tokens + template terminator + 5 input tokens = 8, 22 output budget.
    prompt = BODY | {"messages": [{"role": "user", "content": "12345"}], "max_tokens": 22}
    controls.gate = Event()
    with ThreadPoolExecutor(1) as pool:
        a = pool.submit(c.post, CHAT, json=prompt, headers=h)
        try:
            wait_for(lambda: controls.active == 1)
            b = c.post(CHAT, json=BODY, headers=other)
            assert b.status_code == 429 and b.json()["error"]["code"] == "daily_quota"
            with Session(engine) as db:
                assert (
                    db.scalar(
                        select(Log.reserved_tokens).where(
                            Log.user_id == uid, Log.status == "in_progress"
                        )
                    )
                    == 30
                )
        finally:
            controls.gate.set()
        assert record(engine, a.result()).total_tokens == 12
    with Session(engine) as db:
        assert db.scalar(select(UsageDaily.total_tokens).where(UsageDaily.user_id == uid)) == 92
    assert c.post(CHAT, json=BODY, headers=other).status_code == 200
    assert c.post(CHAT, json=BODY, headers=other).status_code == 429


def test_explicit_expiry_grant_and_default(inference):
    c, engine, uid, kid, h = inference
    admin, *_ = login(engine)
    try:
        uri = "admin/api-keys/" + str(kid)
        expiry = (now() + timedelta(days=2)).isoformat()
        changed = admin.patch(
            uri,
            json={
                "expires_at": expiry,
                "model_ids": [LLM],
                "quota": {"max_output_tokens": 6, "max_input_bytes": 3},
            },
            headers={"If-Match": "1"},
        )
        assert changed.status_code == 200
        assert c.get("/v1/models", headers=h).json()["data"] == [{"id": LLM, "object": "model"}]
        assert c.post(CHAT, json=BODY | {"max_tokens": 7}, headers=h).status_code == 400
        assert (
            c.post(
                CHAT, json=BODY | {"messages": [{"role": "user", "content": "中文"}]}, headers=h
            ).status_code
            == 413
        )
        assert c.post(CHAT, json=BODY, headers=h).status_code == 200
        current = admin.get("admin/settings").json()
        result = admin.patch(
            "admin/settings",
            json={"default_key_ttl_days": 90},
            headers={"If-Match": str(current["version"])},
        )
        assert result.status_code == 200
        try:
            granted = admin.post(
                "admin/api-keys", json={"user_id": str(uid), "name": "ttl", "model_ids": [LLM]}
            )
            assert granted.status_code == 201
            with Session(engine) as db:
                fresh = db.scalar(select(ApiKey).where(ApiKey.user_id == uid, ApiKey.name == "ttl"))
                assert (fresh.expires_at - fresh.created_at).days == 90
                assert db.get(ApiKey, kid).expires_at.isoformat() == expiry
        finally:
            admin.patch(
                "admin/settings",
                json={"default_key_ttl_days": current["default_key_ttl_days"]},
                headers={"If-Match": str(result.json()["version"])},
            )
    finally:
        admin.close()


def test_multiple_live_streams_and_expired_guard(inference):
    c, engine, uid, _kid, h = inference
    controls.delay = 0.6
    with ThreadPoolExecutor(2) as pool:
        tasks = [
            pool.submit(c.post, CHAT, json=BODY | {"stream": True}, headers=h) for _ in range(2)
        ]
        wait_for(lambda: controls.open == 2)
        with Session(engine) as db:
            assert (
                len(
                    db.scalars(
                        select(Log).where(Log.status == "in_progress", Log.user_id == uid)
                    ).all()
                )
                == 2
            )
        assert c.get("/internal/concurrency").json()["global"] == 2
        assert c.post(CHAT, json=BODY, headers=h).status_code == 429
        assert all("[DONE]" in f.result().text for f in tasks)
    assert c.get("/internal/concurrency").json()["global"] == 0


def test_oversize_event_and_unavailable_host(inference, lab, monkeypatch):
    c, engine, _uid, _kid, h = inference
    controls.mode = "big_stream"
    response = c.post(CHAT, json=BODY | {"stream": True}, headers=h)
    assert "[DONE]" not in response.text and "x" * 1000 not in response.text
    assert record(engine, response).error_type == "upstream_event_too_large"
    import httpx

    async def fail(*args, **kwargs):
        raise httpx.ConnectError("unavailable-fixture-secret")

    with monkeypatch.context() as patch:
        patch.setattr(lab[1].client, "send", fail)
        result = c.post(CHAT, json=BODY, headers=h)
        assert result.status_code == 502 and "fixture-secret" not in result.text
    assert c.get("/internal/concurrency").json()["global"] == 0
