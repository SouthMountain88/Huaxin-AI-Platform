"""P5-F3-RC2 isolated Linux profile. No public settings or defaults select this."""

import json
import os
import sys
import threading
import time
from datetime import datetime
from types import SimpleNamespace

from sqlalchemy import text

from app.gateway.protocol import Reject, require

from . import workbench
from .measure import Stop, check
from .plan import routes, schedule


def matrix():
    old = {(r["workload"], r["tier"], r["link"]): r for r in schedule()}
    yield "H", 1, "gateway", 4, 12
    for n in (1, 5, 10, 20, 30):
        for group in "BACD":
            if (group == "C" and n > 10) or (group == "D" and n > 1):
                continue
            for path in ("direct", "gateway", "nginx"):
                row = old[group, n, path]
                yield group, n, path, row["calls"], 0 if path == "direct" else row["measured"] + 1
        if n in (1, 5):
            yield "E", n, "nginx", 3 * n, 18 * n
        if n == 1:
            yield "F", 1, "nginx", 3, 96
            yield "G", 1, "nginx", 1, 8


ROWS = tuple(matrix())
START, END = (
    datetime.fromisoformat("2026-12-19T" + t + ":00+00:00").timestamp() for t in ("16:30", "20:30")
)


class Interlock:
    """Single owner in the instrumented gateway/driver process. Stop on uncertain state."""

    def __init__(self, folder, inspect):
        self.folder = folder
        self.inspect = inspect
        self.lock = threading.Lock()
        self.paused = True
        self.batch = self.total = self.inference = self.probes = 0
        self.ends = 0
        self.log = folder / "dispatch.jsonl"
        self.log.touch(mode=0o600, exist_ok=False)  # no restart or budget reset in-place

    def stop(self):
        self.drained = False
        self.paused = True
        raise Reject(503, "trial_closed")

    def allowed_time(self):
        return START <= time.time() < END - 1200

    def guard(self):
        if (
            self.paused
            or not self.allowed_time()
            or time.monotonic() >= self.ends
            or (self.folder / "stop").exists()
        ):
            self.stop()
        try:
            check(self.inspect())
        except (KeyError, OSError, TypeError, ValueError, Stop):
            self.stop()

    def next_number(self):
        return self.batch + 1

    def open_batch(self, number):
        with self.lock:
            if (
                not self.paused
                or number != self.next_number()
                or number > len(ROWS)
                or (self.batch and not getattr(self, "drained", False))
            ):
                self.stop()
            self.drained = False
            self.batch = number
            self.group, self.tier, self.link, self.submissions, self.templates = ROWS[number - 1]
            self.left = {"llm": self.submissions}
            self.ends = time.monotonic() + 180
            self.paused = False
            self.guard()
            self.record("open")

    def close_batch(self, drained):
        with self.lock:
            self.guard()
            if not drained or self.submissions:
                self.stop()
            self.record("close")
            self.paused = self.drained = True

    def record(self, kind):
        with self.log.open("a", encoding="utf8") as log:
            log.write(
                json.dumps(
                    {
                        "at": time.time(),
                        "batch": self.batch,
                        "kind": kind,
                        "total": self.total,
                        "inference": self.inference,
                        "tokenize": self.probes,
                    }
                )
                + "\n"
            )
            log.flush()
            os.fsync(log.fileno())

    def debit(self, kind):
        with self.lock:
            self.guard()
            if self.total >= 2025:
                self.stop()
            if kind == "tokenize":
                if self.probes >= 850 or self.templates <= 0:
                    self.stop()
                self.templates -= 1
                self.probes += 1
            else:
                if (
                    self.inference >= 1175
                    or self.submissions <= 0
                    or (kind == "direct") != (self.link == "direct")
                ):
                    self.stop()
                self.submissions -= 1
                self.inference += 1
                self.left["llm"] = self.submissions
            self.total += 1
            try:
                self.record(kind)
            except OSError:
                self.stop()

    def submit(self):
        # Count gateway submissions, including subsequent failures, before parsing.
        self.debit("gateway")

    async def check(self, rt, spec, plan):
        self.guard()
        require(
            not plan.meter.mock_counting and rt.budget.summary()["global"] < self.tier,
            "trial_limit",
            429,
        )
        web = self.group in ("E", "F", "G")
        require(plan.row.channel == ("playground" if web else "api_key"), "model_forbidden", 403)
        if spec.model_type == "llm":
            limit = {"H": 64, "A": 256, "B": 300, "C": 256, "D": 256}.get(self.group, 16384)
            require(
                bool(plan.row.reserved_tokens)
                and plan.body["max_tokens"] <= limit
                and plan.body["chat_template_kwargs"]["enable_thinking"] == (self.group == "D"),
                "trial_limit",
                403,
            )
        else:
            require(self.group in ("C", "H"), "model_forbidden", 403)


class LowFrequency(Interlock):
    """Only H and E1 can be consumed before the performance window."""

    def allowed_time(self):
        return START - 16 * 3600 <= time.time() < START

    def next_number(self):
        if self.batch == 0:
            return 1
        if self.batch == 1:
            return next(i for i, row in enumerate(ROWS, 1) if row[:2] == ("E", 1))
        self.stop()


def configure(password, folder, gate):
    if sys.platform != "linux" or os.geteuid() == 0 or not folder.is_absolute():
        raise RuntimeError("Non-root private Linux lab required")
    os.environ["HX_ENV"] = "phase5_real"
    os.environ["HX_CONVERSATION_DIR"] = str(folder / "private")
    cfg = workbench.activate(password, folder / "bootstrap", files=True)
    cfg.frontend_origin = "http://127.0.0.1:18581"
    cfg.limit = gate
    for spec in cfg.catalogue.models:
        mid, url = routes("ubuntu", "direct")[spec.model_type]
        if spec.model_id != mid or not url.endswith(spec.upstream_path):
            raise RuntimeError("Unreviewed binding")
        spec.upstream_base_url = url.removesuffix(spec.upstream_path)
        spec.total_timeout_seconds = 45
        if spec.model_type == "llm":
            spec.tokenizer.reserve = lambda: gate.debit("tokenize")
        else:
            spec.max_input_bytes = 2560
            spec.max_batch_size = 20 if spec.model_type == "reranker" else 2
            spec.tokenizer = SimpleNamespace(implementation="rc2_lab_actual")
            if spec.model_type == "reranker":
                spec.max_top_n = spec.default_top_n = 5

    def verify(engine):
        if engine.url != cfg.database_url:
            raise RuntimeError("Incorrect engine")
        with engine.connect() as c:
            row = c.execute(
                text(
                    "select current_database(),current_user,global_max_concurrency,"
                    "default_max_output_tokens from system_settings where id=1"
                )
            ).one()
            if tuple(row) != (workbench.DB, workbench.DB, 30, 16384):
                raise RuntimeError("Incorrect temporary database")

    cfg.verify = verify
    return cfg
