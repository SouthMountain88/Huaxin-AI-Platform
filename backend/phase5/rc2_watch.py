"""On-host, read-only monitoring. Fail closed when metrics are absent."""

import json
import math
import re
import threading
import time

import httpx
from sqlalchemy import text

from app.core.phase2r import ROUTES
from app.monitor.hardware import devices, host

from .measure import Stop, check


def metric(raw, name):
    hits = re.findall(r"^vllm:" + name + r"(?:\{[^\n]*\})?\s+([0-9.eE+-]+)", raw, re.MULTILINE)
    vals = [float(x) for x in hits]
    if not vals or any(not math.isfinite(v) or v < 0 for v in vals):
        raise Stop("missing metric " + name)
    return vals


class Monitor:
    def __init__(self, root, engine, attended):
        self.attended = attended
        self.root = root
        self.engine = engine
        self.latest = {}
        self.baseline = None
        self.bad = threading.Event()
        self.done = threading.Event()
        self.last_queue = 0
        self.growing = None
        self.n = 0
        self.thread = threading.Thread(target=self.watch, daemon=True)

    def __call__(self):
        if self.bad.is_set() or (self.root / "stop").exists():
            raise Stop("monitor unavailable")
        return self.latest

    def sample(self, client):
        now = time.time()
        rows, count = devices()
        cards = sorted(rows, key=lambda x: x["gpu_index"])
        if (
            count != 4
            or len(cards) != 4
            or any(
                "5090" not in x["gpu_name"]
                or any(
                    x[f] is None
                    for f in (
                        "temperature_c",
                        "power_w",
                        "memory_used_bytes",
                        "memory_total_bytes",
                        "utilization_pct",
                        "processes",
                    )
                )
                for x in cards
            )
        ):
            raise Stop("incomplete device metrics")
        counters = []
        for kind, mid, _, _, _, port, _, _ in ROUTES:
            base = f"http://127.0.0.1:{port}"
            client.get(base + "/health").raise_for_status()
            if not self.n:
                models = client.get(base + "/v1/models").raise_for_status().json()["data"]
                if mid not in {m["id"] for m in models}:
                    raise Stop("wrong model")
            raw = client.get(base + "/metrics").raise_for_status().text
            counters.append(
                (sum(metric(raw, "num_requests_running")), sum(metric(raw, "num_requests_waiting")))
            )
            if kind == "llm":
                kv = max(metric(raw, "kv_cache_usage_perc"))
                preempt = sum(metric(raw, "num_preemptions_total"))
        queue = sum(v[1] for v in counters)
        if queue > self.last_queue:
            self.growing = self.growing or self.previous
        else:
            self.growing = None
        self.previous = now
        self.last_queue = queue
        idle = not any(a or b for a, b in counters)
        if self.baseline is None:
            if not idle:
                raise Stop("busy")
            self.baseline = preempt
        with self.engine.connect() as c:
            pg = list(
                c.execute(
                    text(
                        "select numbackends,xact_commit,tup_inserted,tup_updated,tup_deleted from pg_stat_database where datname=current_database()"
                    )
                ).one()
            )
        data = {
            "sample_time": now,
            "authorized": self.attended(),
            "idle_window": self.attended(),
            "healthy": True,
            "gpu3_idle": not cards[3]["processes"] and cards[3]["utilization_pct"] == 0,
            "temperatures": [x["temperature_c"] for x in cards],
            "kv_peak": kv,
            "preemptions_delta": preempt - self.baseline,
            "waiting_growth_seconds": now - self.growing if self.growing else 0,
            "idle": idle,
            "queues": counters,
            "pg": pg,
        }
        check(data)
        self.latest = data
        self.n += 1
        with (self.root / "resources.jsonl").open("a") as f:
            f.write(json.dumps(data | {"cards": cards, "host": host("/data")}) + "\n")

    def watch(self):
        try:
            self.previous = time.time()
            with httpx.Client(timeout=1.5, trust_env=False) as c:
                while not self.done.is_set():
                    t = time.monotonic()
                    self.sample(c)
                    self.done.wait(max(0.1, 5 - (time.monotonic() - t)))
        except Exception as exc:  # noqa: BLE001 - fail closed without disclosing credentials
            self.error = str(exc) if isinstance(exc, Stop) else type(exc).__name__
            self.bad.set()

    def drain(self):
        start = time.time()
        while time.time() - start < 30:
            state = self()
            if state and state["sample_time"] >= start and state["idle"]:
                check(state)
                with httpx.Client(timeout=2, trust_env=False) as c:
                    if c.get("http://127.0.0.1:18580/internal/concurrency").json()["global"] == 0:
                        return True
            if state:
                check(state)
            time.sleep(0.25)
        raise Stop("not idle")
