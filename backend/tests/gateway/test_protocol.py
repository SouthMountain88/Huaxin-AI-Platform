import json
import time
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ApiKey, UsageDaily, UserModelPermission
from app.db.models import ApiRequestLog as Log
from app.gateway.meter import Meter, tokens
from app.gateway.mock import controls
from app.gateway.protocol import Events

from .support import BODY, CHAT, EMB, EMBED, RERANK, SORT, VEC


def record(db, r):
    with Session(db) as s:
        return s.get(Log, UUID(r.headers["x-request-id"]))


def test_routes(inference):
    c, db, uid, kid, h = inference
    assert c.get("/internal/ready").status_code == 200
    assert c.get("/internal/concurrency", headers=h).status_code == 404
    assert c.get("/v1/models").status_code == 401
    assert c.get("/v1/models", headers={"authorization": "Bearer bad"}).status_code == 401
    assert len(c.get("/v1/models", headers=h).json()["data"]) == 3
    with Session(db) as s:
        assert not s.scalar(select(Log).where(Log.user_id == uid))
    for path, payload in [
        (
            CHAT,
            BODY
            | {
                "messages": BODY["messages"]
                + [{"role": "assistant", "content": "ok"}, {"role": "user", "content": "again"}]
            },
        ),
        (VEC, EMBED),
        (VEC, EMBED | {"input": "test"}),
        (SORT, RERANK),
    ]:
        r = c.post(path, json=payload, headers=h)
        assert r.status_code == 200, r.text[:100]
        row = record(db, r)
        assert (
            row.status == "succeeded"
            and row.token_source == "actual"
            and row.reserved_tokens is None
        )
        assert row.total_tokens == r.json()["usage"]["total_tokens"]
        if path == VEC:
            assert row.vector_count == len(r.json()["data"])
            assert len(r.json()["data"][0]["embedding"]) == 2560
        if path == SORT:
            assert row.scored_document_count == 3
            assert [x["index"] for x in r.json()["results"]] == [2, 1]
    with Session(db) as s:
        assert s.get(ApiKey, kid).last_used_at is not None


def test_authorization(inference):
    c, db, uid, _kid, h = inference
    with Session(db) as s, s.begin():
        s.delete(s.get(UserModelPermission, (uid, EMB)))
    assert EMB not in c.get("/v1/models", headers=h).text
    start = controls.calls
    for url, payload, code in [
        (VEC, EMBED, 403),
        (VEC, BODY, 400),
        (CHAT, BODY | {"model": "unknown"}, 404),
        (CHAT, BODY | {"user_id": str(uid)}, 400),
        (CHAT, BODY | {"url": "https://invalid.invalid"}, 400),
    ]:
        r = c.post(url, json=payload, headers=h)
        assert r.status_code == code and record(db, r).status == "rejected"
    assert controls.calls == start


def test_sse(inference):
    c, db, uid, _kid, h = inference
    controls.mode = "repeat"
    controls.delay = 0.6
    with c.stream(
        "POST",
        CHAT,
        json=BODY | {"stream": True, "stream_options": {"include_usage": True}},
        headers=h,
    ) as r:
        assert r.status_code == 200
        lines = r.iter_lines()
        assert next(line for line in lines if "华" in line)
        first = time.monotonic()
        rest = list(lines)
        assert time.monotonic() - first > 0.3
        assert sum("usage" in line for line in rest) == 2
        assert "data: [DONE]" in rest
    row = record(db, r)
    assert row.total_tokens == 8 and row.token_source == "actual" and row.ttft_ms < row.latency_ms
    with Session(db) as s:
        daily = s.scalar(select(UsageDaily).where(UsageDaily.user_id == uid))
        assert daily.total_tokens == 8 and daily.request_count == 1


def test_all_event_boundaries():
    content = {"choices": [{"delta": {"content": "华a"}}]}
    finish = {"choices": [{"delta": {"content": "b"}, "finish_reason": "stop"}]}
    raw = (
        "data: "
        + json.dumps(content, ensure_ascii=False)
        + "\r\n\r\ndata: "
        + json.dumps(finish)
        + "\n\ndata: [DONE]\n\n"
    ).encode()
    for cut in range(len(raw) + 1):
        meter = Meter("llm")
        p = Events(meter)
        assert b"".join([*p.feed(raw[:cut], 13), *p.feed(raw[cut:], 17)]) == raw
        assert meter.output.count == tokens("华ab") == 4 and meter.done


def test_upstream_validation(inference):
    c, db, _uid, _kid, h = inference
    for mode, url, data in [
        ("order", SORT, RERANK),
        ("index", SORT, RERANK),
        ("dimension", VEC, EMBED),
        ("order", VEC, EMBED),
        ("nan", VEC, EMBED),
        ("huge", CHAT, BODY),
        ("redirect", CHAT, BODY),
        ("5xx", CHAT, BODY),
    ]:
        controls.mode = mode
        r = c.post(url, json=data, headers=h)
        assert r.status_code == 502 and "hidden" not in r.text
        assert record(db, r).status == "failed"
        assert c.get("/internal/concurrency").json()["global"] == 0


def test_hard_limits(inference):
    c, _db, _uid, _kid, h = inference
    start = controls.calls
    for field, value in (
        ("n", 2),
        ("n", True),
        ("max_tokens", 0),
        ("max_tokens", 16385),
        ("max_completion_tokens", 2),
        ("stream", 1),
        ("temperature", 3),
        ("stream_options", {}),
        ("messages", [{"role": "user", "content": "a" * 16384}]),
    ):
        assert c.post(CHAT, json=BODY | {field: value}, headers=h).status_code == 400
    assert c.post(VEC, json=EMBED | {"input": ["a"] * 33}, headers=h).status_code == 400
    assert c.post(VEC, json=EMBED | {"input": ["华" * 11000] * 2}, headers=h).status_code == 413
    assert c.post(SORT, json=RERANK | {"top_n": 4}, headers=h).status_code == 400
    assert c.post(CHAT, content=b" " * 131073, headers=h).status_code == 413
    assert controls.calls == start
