"""P1 one-batch accounting. No timer, network client or unattended entry point."""

import csv
import hashlib
import json
import os
import threading
import time


class Halt(RuntimeError):
    pass


def ensure(value, why):
    if not value:
        raise Halt(why)


def read_rows(path):
    ensure(
        hashlib.sha256(path.read_bytes()).hexdigest()
        == "c05322a3724904e87fd0ddf4004e10f2d70fa5ee0c8601480d6ab55c411b8c76",
        "matrix digest",
    )
    rows = [
        {k: int(v) if v.isdigit() else v for k, v in r.items()} for r in csv.DictReader(path.open())
    ]
    ensure(
        len(rows) == 32
        and [sum(r[k] for r in rows) for k in ("inference", "tokenize", "total_tokens")]
        == [517, 623, 776192],
        "matrix",
    )
    return rows


def safety(s):
    ensure(
        s.get("healthy") and s.get("authorized") and s.get("idle_window") and s.get("gpu3_idle"),
        "health/attendance",
    )
    ensure(0 <= time.time() - s["sample_time"] < 10, "stale")
    ensure(
        len(s["temperatures"]) == 4 and all(0 < t < 80 for t in s["temperatures"]),
        "temperature",
    )
    ensure(
        s["preemptions_delta"] == 0
        and 0 <= s["kv_peak"] < 0.90
        and 0 <= s["waiting_growth_seconds"] < 10,
        "cache/preemption/queue",
    )


class Gate:
    def __init__(self, root, watch, emit, start):
        self.root = root
        self.rows = read_rows(root / "approved.csv")
        self.watch = watch
        self.emit = emit
        self.lock = threading.RLock()
        self.paused = True
        self.halted = False
        self.drain_until = None
        self.cause = None
        self.batch = self.inference = self.probes = self.reserved = self.spent = 0
        self.deadline = start + 10800
        self.wall = time.time() + (self.deadline - time.monotonic())
        self.file = (root / "p1-ledger.jsonl").open("x", encoding="utf8")
        self.record("start")

    def record(self, event, **fields):
        row = dict(
            event=event,
            batch=self.batch,
            utc=time.time(),
            inference=self.inference,
            probes=self.probes,
            reserved=self.reserved,
            spent=self.spent,
            **fields,
        )
        self.file.write(json.dumps(row) + "\n")
        self.file.flush()
        os.fsync(self.file.fileno())
        self.emit(row)

    def stop(self, reason):
        self.halted = self.paused = True
        raise Halt(reason)

    def valid(self, ok, reason):
        if not ok:
            self.stop(reason)

    def guard(self, active=True):
        now = time.monotonic()
        self.valid(not self.halted and not (self.root / "stop").exists(), "stopped")
        self.valid(now < self.deadline - 600 and time.time() < self.wall - 600, "window")
        if active:
            self.valid(not self.paused and now < self.ends, "batch expired")
        try:
            safety(self.watch())
        except Exception:  # noqa: BLE001 - fail closed on any transport, guard or monitor fault
            self.stop("unsafe monitor")

    def begin(self, n, confirmation):
        with self.lock:
            self.guard(False)
            self.valid(
                self.paused
                and self.drain_until is None
                and n == self.batch + 1
                and n <= len(self.rows)
                and confirmation == f"GO {n}"
                and self.watch()["idle"],
                "order/idle",
            )
            r = self.rows[n - 1]
            self.row = r
            self.batch = n
            self.tier = r["concurrency"]
            self.ends = time.monotonic() + min(180, r["wall_seconds"])
            self.valid(self.ends + 630 < self.deadline, "window remaining")
            self.submissions = r["inference"]
            self.left = {"llm": self.submissions}
            self.templates = r["tokenize"]
            self.ri = self.ro = self.charge = self.checked = 0
            self.paused = False
            self.record("open", limits=r)

    def freeze(self, reason):
        with self.lock:
            if self.drain_until is None:
                self.drain_until = time.monotonic() + 30
                self.cause = reason
                self.emit(
                    {"event": "freeze", "batch": self.batch, "reason": reason, "utc": time.time()}
                )

    def dispatch(self):
        self.guard()
        ensure(self.drain_until is None, "dispatch stopped")

    def debit(self, kind, cid=None):
        with self.lock:
            self.guard()
            if kind != "tokenize":
                self.dispatch()
            self.valid(self.probes + self.inference < 1140, "calls")
            if kind == "tokenize":
                self.valid(self.probes < 623 and self.templates > 0, "tokenizer")
                self.templates -= 1
                self.probes += 1
            else:
                self.valid(
                    self.inference < 517
                    and self.submissions > 0
                    and (kind == "direct") == (self.row["path"] == "direct"),
                    "inference",
                )
                self.inference += 1
                self.submissions -= 1
                self.left["llm"] = self.submissions
            try:
                self.record(kind, cid=cid)
            except Exception:  # noqa: BLE001 - fail closed on any transport, guard or monitor fault
                self.stop("ledger")

    def submit(self):
        pass  # charged by the isolated transport before dispatch

    def reserve(self, ip, op, rid):
        with self.lock:
            self.guard()
            r = self.row
            self.valid(
                ip > 0
                and op >= 0
                and ip + op <= 16384
                and self.checked < r["inference"] - self.submissions,
                "invalid reservation",
            )
            self.valid(
                self.ri + ip <= r["input_tokens"]
                and self.ro + op <= r["output_tokens"]
                and self.charge + ip + op <= r["total_tokens"]
                and self.reserved + ip + op <= 776192,
                "token cap",
            )
            self.ri += ip
            self.ro += op
            self.charge += ip + op
            self.reserved += ip + op
            self.checked += 1
            self.record("reserve", ip=ip, op=op, rid=str(rid))

    async def check(self, rt, spec, plan):
        self.guard()
        self.valid(
            not plan.meter.mock_counting and rt.budget.summary()["global"] < self.tier,
            "concurrency",
        )
        channel = plan.row.channel
        r = self.row
        self.valid(
            channel
            in (
                ("api_key", "playground")
                if r["path"] == "mixed"
                else (("playground",) if r["path"] == "web" else ("api_key",))
            ),
            "channel",
        )
        kind = spec.model_type
        if kind == "llm":
            out = plan.body["max_tokens"]
            self.valid(
                bool(plan.row.reserved_tokens)
                and plan.body["chat_template_kwargs"]["enable_thinking"]
                == (r["scene"] == "thinking"),
                "template",
            )
            ip = plan.row.reserved_tokens - out
        else:
            self.valid(
                r["scene"] in ("warm-sdk", "pipeline", "web-service", kind, "rerank"),
                "route",
            )
            ip = (
                (128 if r["scene"] in ("web-service", "pipeline") else 1024)
                if kind == "embedding"
                else (1024 if r["scene"] == "warm-sdk" else 2048)
            )
            out = 0
        self.reserve(ip, out, plan.row.request_id)

    def close(self, drained, actual):
        with self.lock:
            self.guard()
            self.valid(
                drained
                and self.watch()["idle"]
                and self.submissions == 0
                and self.checked == self.row["inference"],
                "drain/count",
            )
            self.valid(0 < actual <= self.charge, "reconcile")
            self.spent += actual
            self.paused = True
            self.record("close", actual=actual)
