import asyncio
import json
import time

import pytest

from phase5 import rc2
from phase5.measure import Stop
from phase5.rc2_performance import Performance, run_one


def test_closed_window_cannot_dispatch():
    with pytest.raises(Stop):
        asyncio.run(run_one(None, None, None, None, None, None))


def test_performance_carries_only_settled_batches(tmp_path):
    report = tmp_path / "receipt"
    rows = [
        {"phase": "settled", "restore": True, "daily": [7, 900]},
        {
            "debits": [
                {"batch": 1, "kind": "close"},
                {"batch": 14, "kind": "close", "inference": 7, "tokenize": 12, "total": 19},
            ]
        },
        {"same_services": True, "removed": True},
    ]
    report.write_text("\n".join(map(json.dumps, rows)))
    g = Performance(tmp_path, None, report)
    assert g.total == 19 and g.next_number() == 2
    g.batch = 13
    assert g.next_number() == 15
    rows[-1]["removed"] = False
    report.write_text("\n".join(map(json.dumps, rows)))
    with pytest.raises(Stop):
        Performance(tmp_path, None, report)


def test_direct_gate_and_time(tmp_path, monkeypatch):
    monkeypatch.setattr(rc2, "START", time.time() - 1)
    monkeypatch.setattr(rc2, "END", time.time() + 2000)

    def state():
        return {
            "authorized": True,
            "idle_window": True,
            "healthy": True,
            "gpu3_idle": True,
            "preemptions_delta": 0,
            "temperatures": [40] * 4,
            "kv_peak": 0.1,
            "waiting_growth_seconds": 0,
            "sample_time": time.time(),
        }

    g = rc2.Interlock(tmp_path, state)
    g.open_batch(1)
    for _ in range(4):
        g.submit()
    g.close_batch(True)
    g.open_batch(2)
    for _ in range(3):
        g.debit("direct")
    g.close_batch(True)
    assert g.total == 7
