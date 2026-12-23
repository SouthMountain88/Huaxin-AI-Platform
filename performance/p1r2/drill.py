"""No network. Audit the frozen matrix, guards and fault receipts."""

import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path
from shutil import copyfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from outcomes import export, reduce_events
from p1gate import Gate, Halt, safety
from verify import OUT, sha, verify


def safe():
    return {
        "healthy": True,
        "authorized": True,
        "idle_window": True,
        "gpu3_idle": True,
        "sample_time": time.time(),
        "temperatures": [40] * 4,
        "kv_peak": 0.01,
        "preemptions_delta": 0,
        "waiting_growth_seconds": 0,
        "idle": True,
    }


def rejects(fn):
    try:
        fn()
    except Halt:
        return
    raise AssertionError("permitted")


def gates():
    for key, value in [
        ("healthy", False),
        ("authorized", False),
        ("idle_window", False),
        ("gpu3_idle", False),
        ("temperatures", [80] * 4),
        ("kv_peak", 0.9),
        ("preemptions_delta", 1),
        ("waiting_growth_seconds", 10),
        ("sample_time", 0),
    ]:
        rejects(lambda key=key, value=value: safety(safe() | {key: value}))
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        root = Path(tmp)
        copyfile(Path(__file__).with_name("approved.csv"), root / "approved.csv")
        log = []
        gate = Gate(root, safe, log.append, time.monotonic())
        for n, row in enumerate(gate.rows, 1):
            gate.begin(n, f"GO {n}")
            for _ in range(row["tokenize"]):
                gate.debit("tokenize")
            for i in range(row["inference"]):
                gate.debit("direct" if row["path"] == "direct" else "gateway", str(i))
                gate.reserve(1, 0, str(i))
            gate.close(True, row["inference"])
        assert (gate.inference, gate.probes) == (517, 623)
        rejects(lambda: gate.begin(33, "GO 33"))
        gate.file.close()
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        root = Path(tmp)
        copyfile(Path(__file__).with_name("approved.csv"), root / "approved.csv")
        gate = Gate(root, safe, log.append, time.monotonic())
        assert 7190 < gate.deadline - time.monotonic() <= 7200
        gate.begin(1, "GO 1")
        gate.debit("gateway", "a")
        gate.freeze("429")
        end = gate.drain_until
        rejects(lambda: gate.debit("gateway", "b"))
        gate.freeze("again")
        assert gate.drain_until == end and 29 < end - time.monotonic() <= 30 and gate.inference == 1
        gate.file.close()


async def emergency():
    from types import SimpleNamespace

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    from p1lab import perform

    for mode in ("unsafe", "expired"):
        await emergency_case(mode, SimpleNamespace, perform)


async def emergency_case(mode, SimpleNamespace, perform):
    events = []

    async def in_flight():
        try:
            await asyncio.sleep(3)
        finally:
            events.append({"event": "cancelled"})

    calls = []

    def guard(mode=mode):
        calls.append(1)
        if len(calls) > 1:
            if mode == "unsafe":
                raise Halt("monitor lost")
            g.drain_until = time.monotonic() - 1

    g = SimpleNamespace(guard=guard, drain_until=None, batch=1, halted=False)
    driver = SimpleNamespace(g=g, emit=events.append, batch=in_flight)
    try:
        await perform(driver, None)
    except Halt:
        assert g.halted and [x["event"] for x in events] == ["forced_cancel", "cancelled"]
    else:
        raise AssertionError("emergency stop failed")


def evidence(name):
    p = OUT / (name + ".jsonl")
    rows = export(p)
    assert len({r["cid"] for r in rows}) == len(rows)
    assert all(x["released"] and x["gateway"] == "received" for x in rows)
    a = [json.loads(t) for t in p.read_bytes().splitlines()]
    check = next(x for x in a if x["event"] == "audit")
    assert not check["pending"] and not check["differences"]
    settled = [x for x in rows if x["status"] == "succeeded"]
    assert all(x["upstream"] == "responded" and x["source"] == "actual" for x in settled)
    daily = next(x for x in a if x["event"] == "final_db")["daily"]
    assert daily == [len(settled), sum(x["tokens"] for x in settled)]
    if name == "offline":
        assert not any(x["event"] in ("unsafe", "halt", "freeze", "forced_cancel") for x in a)
        assert any(x["event"] == "offline_idle" and x["gateway"] == 0 for x in a)
    if name == "fault-timeout":
        assert len(rows) == 35 and len(settled) == 34 and rows[-1]["layer"] == "decode"
        f = next(x for x in a if x["event"] == "freeze")
        assert not any(x["event"] == "gateway" and x["utc"] > f["utc"] for x in a)
        assert any(
            x["event"] == "server" and x["stage"] == "terminal" and x["utc"] > f["utc"] for x in a
        )
    else:
        assert len(settled) == len(rows) == (42 if name == "extended-offline" else 35)
        assert a[-1]["event"] == "end" and a[-1]["batch"] == (
            12 if name == "extended-offline" else 8
        )
        n = 9 if name == "extended-offline" else 5
        assert [x["op"] for x in a if x.get("batch") == n and x["event"] == "reserve"] == [
            640,
            640,
            768,
        ]
    return {"submitted": len(rows), "daily": daily, "audit": check, "sha": sha(p)}


if __name__ == "__main__":
    verify()
    gates()
    asyncio.run(emergency())
    for reason, layer in [
        ("image_queue_full", "decode"),
        ("concurrency_limit", "admission"),
        ("upstream_rate_limit", "upstream"),
    ]:
        x = reduce_events(
            [
                {"event": "gateway", "batch": 1, "cid": "x"},
                {"event": "server", "stage": "rejected", "cid": "x", "reason": reason, "http": 429},
            ]
        )[0]
        assert x["layer"] == layer and x["gateway"] == "unconfirmed"
    result = {"offline": evidence("offline")}
    events = [json.loads(x) for x in (OUT / "offline.jsonl").read_bytes().splitlines()]
    p = [x for x in events if x["event"] == "image_probe"]
    for b, n in [(2, 1), (3, 5), (4, 3), (6, 5), (7, 5)]:
        subset = [x for x in p if x["batch"] == b]
        counts = {
            k: sum(x["phase"] == k for x in subset) for k in ("enter", "slot", "worker", "free")
        }
        assert all(v == n for v in counts.values()), counts
        assert max(x.get("active", 0) for x in subset) <= 2
        assert [x["active"] for x in subset if x["phase"] == "free"][-1] == 0
        for r in [x["rid"] for x in subset if x["phase"] == "worker"]:
            assert any(x["rid"] == r and x["phase"] == "visible" for x in subset)
    assert max(x.get("waiting", 0) for x in p) > 0
    result["telemetry"] = len(p)
    print(result)
    (OUT / "checks.json").write_text(json.dumps(result, indent=2))
