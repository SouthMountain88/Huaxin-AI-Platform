import time

import pytest

from app.gateway.protocol import Reject
from phase5 import rc2
from phase5.measure import Stop
from phase5.rc2_watch import metric


def state():
    return {
        "authorized": True,
        "idle_window": True,
        "healthy": True,
        "gpu3_idle": True,
        "preemptions_delta": 0,
        "temperatures": [40] * 4,
        "kv_peak": 0.5,
        "waiting_growth_seconds": 0,
        "sample_time": time.time(),
    }


def test_matrix():
    assert len(rc2.ROWS) == 47
    assert [sum(r[i] for r in rc2.ROWS) for i in (3, 4)] == [1175, 850]
    assert max(r[1] for r in rc2.ROWS) == 30


def test_wrong_window(tmp_path, monkeypatch):
    monkeypatch.setattr(rc2, "START", time.time() + 60)
    with pytest.raises(Reject):
        rc2.Interlock(tmp_path, state).open_batch(1)


def test_low_does_not_unlock_performance(tmp_path, monkeypatch):
    monkeypatch.setattr(rc2, "START", time.time() + 60)
    g = rc2.LowFrequency(tmp_path, state)
    for i, n in [(1, 4), (14, 3)]:
        g.open_batch(i)
        for _ in range(n):
            g.submit()
            g.debit("tokenize")
        g.close_batch(True)
    assert (g.inference, g.probes, g.total) == (7, 7, 14)
    with pytest.raises(Reject):
        g.open_batch(15)
    with pytest.raises(FileExistsError):
        rc2.LowFrequency(tmp_path, state)


@pytest.mark.parametrize(
    "fault",
    ["templates", "drain", "idle", "total", "health", "wrong_link", "deadline", "stop", "stale"],
)
def test_fails_closed(fault, tmp_path, monkeypatch):
    monkeypatch.setattr(rc2, "START", time.time() + 60)
    snap = state()
    g = rc2.LowFrequency(tmp_path, lambda: snap)
    g.open_batch(1)
    if fault == "templates":
        for _ in range(12):
            g.debit("tokenize")
    if fault == "health":
        snap.update(temperatures=[40, 40, 80, 40])
    if fault == "idle":
        snap.update(idle_window=False)
    if fault == "total":
        g.total = 2025
    if fault == "deadline":
        g.ends = 0
    if fault == "stop":
        (tmp_path / "stop").touch()
    if fault == "stale":
        snap.update(sample_time=time.time() - 11)
    with pytest.raises(Reject):
        if fault == "drain":
            g.close_batch(False)
        elif fault == "wrong_link":
            g.debit("direct")
        else:
            g.debit("tokenize")
    assert g.paused


def test_prometheus_missing():
    assert metric('vllm:num_requests_running{engine="0"} 1.0\n', "num_requests_running") == [1]
    with pytest.raises(Stop):
        metric("", "num_requests_running")
