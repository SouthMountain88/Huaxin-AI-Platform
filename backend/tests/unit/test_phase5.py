import asyncio
import json
import time

import httpx
import pytest

from phase5.measure import Batch, Stop, check, percentile, summary
from phase5.plan import guide, manifest, routes


def healthy():
    return {
        "authorized": True,
        "idle_window": True,
        "healthy": True,
        "gpu3_idle": True,
        "preemptions_delta": 0,
        "sample_time": time.time(),
        "temperatures": [40] * 4,
        "waiting_growth_seconds": 0,
        "kv_peak": 0.5,
    }


def test_budget_routes_and_locked_profile():
    plan = manifest()
    assert plan["sent"] == 0 and len(plan["batches"]) == 48
    assert sum(plan["low"].values()) == 24 and plan["web"] == 5
    assert len(list(guide())) == 12 and all("127.0.0.1:18580/v1" in x["code"] for x in guide())
    assert plan["totals"] == {
        "calls": 2067,
        "input_estimate": 2500416,
        "output_cap": 336804,
        "warmup": 48,
        "measured": 1197,
    }
    assert routes("ubuntu", "direct")["reranker"][1] == "http://127.0.0.1:8002/rerank"
    assert routes("windows", "nginx")["reranker"][1] == "http://127.0.0.1:18581/v1/rerank"
    with pytest.raises(ValueError):
        routes("windows", "production")
    with pytest.raises(Stop, match="locked"):
        asyncio.run(Batch("ubuntu", "direct", "A", 1, healthy, print).run())


def test_stop_before_dispatch():
    for change in [
        {"authorized": False},
        {"healthy": False},
        {"temperatures": [40, 80, 45, 35]},
        {"sample_time": time.time() - 11},
        {"gpu3_idle": False},
        {"kv_peak": 0.9},
        {"preemptions_delta": 1},
        {"waiting_growth_seconds": 10},
        {"idle_window": False},
    ]:
        with pytest.raises(Stop):
            check(healthy() | change)
    for job in [
        ("direct", "A", 50, ()),
        ("direct", "D", 5, ()),
        ("direct", "B", 1, ("forbidden",)),
        ("nginx", "C", 5, ("same",) * 5),
        ("gateway", "smoke", 1, ()),
    ]:
        path, scenario, n, keys = job
        with pytest.raises(Stop):
            asyncio.run(
                Batch("windows", path, scenario, n, healthy, print).run(
                    keys, fixture=httpx.MockTransport(lambda _: pytest.fail())
                )
            )


def test_pipeline_offline_and_measurement_denominators():
    events = []

    def respond(request):
        assert "authorization" not in request.headers
        body = json.loads(request.content)
        if request.url.port == 18311:
            return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1] * 2560}]})
        if request.url.port == 18312:
            assert len(body["documents"]) == 20 and body["top_n"] == 5
            return httpx.Response(
                200, json={"results": [{"index": i, "relevance_score": 1 / i} for i in range(1, 6)]}
            )
        assert request.url.port == 18310 and "5 组" in body["messages"][0]["content"]
        chunks = [
            {"choices": [{"delta": {"content": "OK"}, "finish_reason": "stop"}]},
            {
                "choices": [],
                "usage": {"prompt_tokens": 40, "completion_tokens": 1, "total_tokens": 41},
            },
        ]
        msg = "".join(f"data: {json.dumps(v)}\n\n" for v in chunks) + "data: [DONE]\n\n"
        return httpx.Response(
            200, headers={"Content-Type": "text/event-stream"}, content=msg.encode()
        )

    result = asyncio.run(
        Batch("windows", "direct", "C", 1, healthy, events.append).run(
            fixture=httpx.MockTransport(respond)
        )
    )
    assert result["sent"] == 9 and len(events) == 18
    llm = [r for r in events if r["kind"] == "llm"]
    stats = summary(llm, 2)
    assert stats["submitted"] == stats["ok"] == 2 and stats["rps"] == 1
    assert stats["total_per_s"] == 41 and stats["ttft_ms"]["p99"] is None
    assert percentile(range(1, 101))["p99"] == 99
    rank = summary([r for r in events if r["kind"] == "reranker"], 2)
    assert rank["scored_document_count_per_s"] is None and rank["total_per_s"] is None
    with pytest.raises(Stop):
        summary(llm[:-1], 2)


def test_abort_on_first_rejection_no_retry():
    events = []

    def reject(_):
        return httpx.Response(429, json={"error": {"param": "model"}})

    with pytest.raises(ExceptionGroup):
        asyncio.run(
            Batch("windows", "direct", "A", 1, healthy, events.append).run(
                fixture=httpx.MockTransport(reject)
            )
        )
    assert len(events) == 2 and events[-1]["layer"] == "model" and events[-1]["status"] == 429


def test_window_requires_exact_scope_and_single_use(tmp_path):
    from phase5.measure import Window
    from phase5.plan import config

    now = time.time()
    path = tmp_path / "unit.json"
    data = {
        "location": "windows",
        "link": "direct",
        "workload": "smoke",
        "tier": 1,
        "start_utc": now - 1,
        "end_utc": now + 5,
        "owner_reference": "offline-unit",
        "approved": True,
        "thresholds": config()["stop"],
    }
    path.write_text(json.dumps(data), encoding="utf8")
    window = Window(path)
    with pytest.raises(Stop):
        window.claim(Batch("windows", "direct", "B", 5, healthy, print))
    job = Batch("windows", "direct", "smoke", 1, healthy, print)
    window.claim(job)
    with pytest.raises(FileExistsError):
        window.claim(job)
