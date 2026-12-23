"""One explicitly selected batch. No background traffic or automatic promotion.

The owner-approved runner must supply its live safety interlock, expendable
test credentials and append-only event sink. No network entry point by default.
"""

import asyncio
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import httpx

from app.core.model_config import load_model_config
from app.gateway.meter import Meter
from app.gateway.protocol import Events, parse, validate

from .plan import cases, config, routes, schedule, smoke

SPECS = {s.model_type: s for s in load_model_config().models}


class Stop(RuntimeError):
    pass


def check(snapshot):
    limits = config()["stop"]
    if not (
        snapshot["authorized"] is True
        and snapshot["idle_window"] is True
        and snapshot["healthy"] is True
        and snapshot["gpu3_idle"] is True
        and snapshot["preemptions_delta"] == 0
        and 0 <= time.time() - snapshot["sample_time"] < limits["stale_seconds"]
        and len(snapshot["temperatures"]) == 4
        and all(0 < t < limits["temperature_c"] for t in snapshot["temperatures"])
        and 0 <= snapshot["waiting_growth_seconds"] < limits["queue_growth_seconds"]
        and 0 <= snapshot["kv_peak"] < limits["kv_fraction"]
    ):
        raise Stop("missing approval or unsafe telemetry")


def percentile(values):
    vals = sorted(x for x in values if x is not None)
    return {
        "n": len(vals),
        **{
            f"p{k}": vals[math.ceil(k * len(vals) / 100) - 1]
            if vals and (k != 99 or len(vals) >= 100)
            else None
            for k in (50, 95, 99)
        },
    }


def summary(events, seconds):
    """Per model and batch. Admission counts require a subsequent DB join."""
    if seconds <= 0:
        raise ValueError("Require measured wall time")
    measured = [r for r in events if not r["warmup"]]
    rows = [r for r in measured if r["outcome"] != "dispatch"]
    issued = [r["client_id"] for r in measured if r["outcome"] == "dispatch"]
    if len(set(issued)) != len(issued) or sorted(issued) != sorted(r["client_id"] for r in rows):
        raise Stop("missing or duplicate result")
    ok = [r for r in rows if r["outcome"] == "ok"]
    result = {
        "submitted": len(rows),
        "ok": len(ok),
        "success_rate": len(ok) / len(rows) if rows else None,
        "rps": len(ok) / seconds,
        "rejected_429": sum(r.get("status") == 429 for r in rows),
        "pipeline_ms": percentile(r["pipeline_ms"] for r in ok),
        "duration_ms": percentile(r["duration_ms"] for r in ok),
        "ttft_ms": percentile(r.get("ttft_ms") for r in ok),
        "pipeline_ttft_ms": percentile(r.get("pipeline_ttft_ms") for r in ok),
    }
    for key in ("input", "output", "total", "vector_count", "scored_document_count"):
        known = [r[key] for r in ok if r.get(key) is not None]
        result[key + "_samples"] = len(known)
        result[key + "_per_s"] = sum(known) / seconds if known and len(known) == len(ok) else None
    out = [r for r in ok if r.get("output")]
    result["ms_per_output_token"] = (
        sum(r["duration_ms"] for r in out) / sum(r["output"] for r in out) if out else None
    )
    return result


@dataclass(frozen=True)
class Window:
    """Separate, one-use approval record supplied only after review, never part of the profile."""

    file: Path

    def verify(self, batch):
        data = parse(self.file.read_bytes())
        if not (
            data["approved"] is True
            and data["owner_reference"].strip()
            and data["location"] == batch.location
            and data["link"] == batch.link
            and data["workload"] == batch.workload
            and data["tier"] == batch.tier
            and data["start_utc"] <= time.time() < data["end_utc"]
            and data["end_utc"] - data["start_utc"] <= 180
            and data["thresholds"] == config()["stop"]
        ):
            raise Stop("Window not approved, expired or wrong batch")

    def claim(self, batch):
        self.verify(batch)
        with self.file.with_suffix(".used").open("x", encoding="utf8") as f:
            f.write(str(time.time()))


@dataclass
class Batch:
    location: str
    link: str
    workload: str
    tier: int
    inspect: Callable[[], dict]
    record: Callable[[dict], None]

    async def run(self, keys=(), *, fixture=None, window: Window | None = None):
        if fixture is None and window is None:
            raise Stop("Real execution is locked pending review of the host and window")
        routeset = routes(self.location, self.link)
        low = self.workload == "smoke"
        if low:
            if self.link == "gateway" or self.tier != 1:
                raise Stop("Gateway low calls are the separately counted 12 examples")
            cap = 3
        else:
            valid = next(
                (
                    v
                    for v in schedule()
                    if (v["workload"], v["tier"], v["link"])
                    == (self.workload, self.tier, self.link)
                ),
                None,
            )
            if not valid:
                raise Stop("Unapproved tier")
            cap = valid["calls"]
        if self.link == "direct":
            if keys:
                raise Stop("No platform credentials to direct routes")
        elif len(set(keys)) != self.tier or len(keys) != self.tier or not all(keys):
            raise Stop("One distinct temporary identity per lane")

        def guard_state():
            if fixture is None:
                window.verify(self)
            check(self.inspect())

        limits = config()["stop"]
        left = cap
        active = peak = 0

        async def request(client, lane, serial, warm, kind, payload, start):
            nonlocal left, active, peak
            guard_state()
            if left <= 0:
                raise Stop("Budget exhausted")
            left -= 1
            mid, url = routeset[kind]
            body = {"model": mid, **payload}
            headers = {"Accept-Encoding": "identity"}
            if keys:
                headers["Authorization"] = "Bearer " + keys[lane]
            event = {
                "link": self.link,
                "location": self.location,
                "workload": self.workload,
                "tier": self.tier,
                "serial": serial,
                "kind": kind,
                "warmup": warm,
                "client_id": str(uuid4()),
                "utc": time.time(),
            }
            self.record(event | {"outcome": "dispatch"})
            tic = time.perf_counter()
            active += 1
            peak = max(active, peak)
            meter = Meter(kind, mock_counting=False)
            event["outcome"] = "failed"
            hits = None
            try:
                async with (
                    asyncio.timeout(limits["response_seconds"]),
                    client.stream("POST", url, json=body, headers=headers) as reply,
                ):
                    event["status"] = reply.status_code
                    if keys:
                        from uuid import UUID

                        event["request_id"] = str(UUID(reply.headers["x-request-id"]))
                    if reply.status_code != 200:
                        if reply.status_code == 429:
                            obj = parse(await reply.aread())
                            level = obj.get("error", {}).get("param")
                            if level in ("user", "key", "model", "global", "account_type"):
                                event["layer"] = level
                        raise Stop("HTTP rejection")
                    spec = SPECS[kind]
                    if kind == "llm":
                        if not reply.headers.get("content-type", "").startswith(
                            "text/event-stream"
                        ):
                            raise Stop("Wrong content type")
                        reader = Events(meter)
                        size = done = 0
                        async with asyncio.timeout_at(
                            asyncio.get_running_loop().time()
                            + max(0, limits["first_text_seconds"] - (time.perf_counter() - start))
                        ) as first:
                            async for part in reply.aiter_bytes():
                                size += len(part)
                                if size > spec.max_response_bytes:
                                    raise Stop("Oversize SSE")
                                for _ in reader.feed(part, 1000 * (time.perf_counter() - tic)):
                                    if meter.ttft is not None:
                                        first.reschedule(None)
                                    if meter.done:
                                        done += 1
                                if meter.done:
                                    break
                        event.update(ttft_ms=meter.ttft, done=done)
                        if meter.ttft is not None:
                            event["pipeline_ttft_ms"] = 1000 * (tic - start) + meter.ttft
                        if (
                            done != 1
                            or not meter.finish
                            or (meter.ttft is None and self.workload != "D")
                        ):
                            raise Stop("Incomplete stream")
                    else:
                        buf = bytearray()
                        async for part in reply.aiter_bytes():
                            buf.extend(part)
                            if len(buf) > spec.max_response_bytes:
                                raise Stop("Oversize response")
                        obj = parse(buf)
                        validate(spec, body, obj, meter)
                        if kind == "reranker":
                            hits = [r["index"] for r in obj["results"]]
                            if low and hits != [1]:
                                raise Stop("Unexpected rank")
                            event["returned_indices"] = hits
                    event.update(meter.actual | meter.counts)
                    event["source"] = "actual" if "total" in meter.actual else "unknown"
                    event["outcome"] = "ok"
                    return hits
            except (TimeoutError, httpx.TimeoutException):
                event["outcome"] = "timeout"
                raise
            except asyncio.CancelledError:
                event["outcome"] = "cancelled"
                raise
            finally:
                active -= 1
                event["duration_ms"] = 1000 * (time.perf_counter() - tic)
                event["pipeline_ms"] = 1000 * (time.perf_counter() - start)
                self.record(event)

        async def transaction(client, lane, serial, warm):
            start = time.perf_counter()
            seq = smoke() if low else cases(self.workload, serial)
            hits = None
            while True:
                try:
                    kind, payload = seq.send(hits)
                except StopIteration:
                    break
                hits = await request(
                    client, lane, serial, warm, kind, payload, time.perf_counter() if low else start
                )

        async def watch():
            while True:
                guard_state()
                await asyncio.sleep(0.5)

        guard_state()
        if fixture is None:
            window.claim(self)
        if fixture is not None and not isinstance(fixture, httpx.MockTransport):
            raise Stop("Invalid test transport")
        async with (
            asyncio.timeout(180),
            httpx.AsyncClient(
                trust_env=False,
                follow_redirects=False,
                transport=fixture,
                timeout=httpx.Timeout(45, connect=3),
            ) as client,
            asyncio.TaskGroup() as guard,
        ):
            monitor = guard.create_task(watch())
            await transaction(client, 0, 0, not low)
            start = time.perf_counter()
            if not low:
                for wave in range(3 if self.workload == "D" else 2):
                    async with asyncio.TaskGroup() as jobs:
                        for lane in range(self.tier):
                            jobs.create_task(
                                transaction(client, lane, 1 + lane + wave * self.tier, False)
                            )
            elapsed = time.perf_counter() - start
            guard_state()
            monitor.cancel()
        return {
            "sent": cap - left,
            "peak_client": peak,
            "measurement_seconds": None if low else elapsed,
        }
