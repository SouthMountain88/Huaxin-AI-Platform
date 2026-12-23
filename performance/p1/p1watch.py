"""Foreground-only, attended P1 monitor and stop channel."""

import json
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import time

import httpx
import psutil
from p1gate import Halt, ensure, safety
from phase5.rc2_watch import Monitor
from sqlalchemy import text


def services():
    output = subprocess.check_output(
        [
            "systemctl",
            "show",
            "huaxin-ai@llm",
            "huaxin-ai@embedding",
            "huaxin-ai@reranker",
            "nginx",
            "-p",
            "Id,MainPID,NRestarts,ActiveState,ActiveEnterTimestamp",
        ],
        text=True,
        timeout=3,
    )
    ensure(output.count("ActiveState=active") == 4, "service")
    return output


class Live(Monitor):
    def sample(self, c):
        super().sample(c)
        check = self.latest.copy()
        ensure(services() == self.before, "service restart")

        gw = (
            c.get("http://127.0.0.1:18580/internal/concurrency")
            .raise_for_status()
            .json()
        )
        c.get("http://127.0.0.1:18580/internal/ready").raise_for_status()
        c.get("http://127.0.0.1:18582/internal/ready").raise_for_status()
        ensure(
            sum(a + b for a, b in check["queues"]) <= self.g.tier
            if self.g.batch
            else check["idle"],
            "unexpected traffic",
        )
        raw = (
            ""
            if self.before == "synthetic"
            else c.get("http://127.0.0.1:8010/metrics").raise_for_status().text
        )
        hist = [
            line
            for line in raw.splitlines()
            if re.match("^vllm:request_queue_time_seconds_(sum|count|bucket)", line)
        ]
        with self.engine.connect() as db:
            active, wal = db.execute(
                text(
                    "select (select count(*) from pg_stat_activity where datname=current_database() and state='active'), pg_wal_lsn_diff(pg_current_wal_lsn(),'0/0')::bigint"
                )
            ).one()
        io = psutil.disk_io_counters()
        with (self.root / "resources.jsonl").open() as f:
            f.seek(self.offset)
            detail = json.loads(f.readline())
            self.offset = f.tell()
        detail["host"].pop("hostname", None)
        detail.update(
            event="monitor",
            utc=time.time(),
            batch=self.g.batch,
            gw=gw["global"],
            pg_active=active,
            wal=wal,
            queue_hist=hist,
            rss=psutil.Process().memory_info().rss,
            read_bytes=io.read_bytes,
            write_bytes=io.write_bytes,
        )
        self.emit(detail)
        self.confirmed = check

    def watch(self):
        self.previous = time.time()
        try:
            with httpx.Client(trust_env=False, timeout=1.5) as c:
                while not self.done.is_set():
                    tick = time.monotonic()
                    self.sample(c)
                    self.done.wait(max(0.1, 2 - (time.monotonic() - tick)))
        except Exception as e:
            self.error = type(e).__name__
            self.bad.set()
            self.emit(dict(event="unsafe", error=self.error, latest=self.latest))


class Attended:
    def __init__(self, root, emit):
        ensure(
            os.environ.pop("P1_MODE", "") == "attended"
            and str(root).startswith("/tmp/hx-p1-"),
            "no live authorization",
        )
        self.root = root
        self.emit = emit
        self.start = time.monotonic()
        self.parent = os.getppid()
        self.beat = self.start
        self.q = queue.Queue()
        self.stopped = False

        def receive():
            try:
                for line in sys.stdin:
                    msg = line.strip()
                    if msg == "STOP":
                        break
                    if msg == "PING":
                        self.beat = time.monotonic()
                    elif msg:
                        self.q.put(msg)
            finally:
                self.stopped = True
                (root / "stop").touch()

        threading.Thread(target=receive, daemon=True).start()

    def alive(self):
        return (
            not self.stopped
            and os.getppid() == self.parent
            and time.monotonic() - self.beat < 7
        )

    def snapshot(self):
        ensure(self.alive() and not self.m.bad.is_set(), "monitor lost")
        return self.m.confirmed

    def start_monitor(self, engine, g):
        self.m = m = Live(self.root, engine, self.alive)
        m.g = g
        m.offset = 0
        m.before = services()
        m.emit = self.emit
        m.confirmed = {}
        m.thread.start()
        self.drain()

    def drain(self):
        start = time.monotonic()
        cutoff = time.time()
        while time.monotonic() - start < 30:
            s = self.snapshot()
            if s:
                safety(s)
                if s["idle"] and s["sample_time"] >= cutoff:
                    with httpx.Client(timeout=1.5, trust_env=False) as c:
                        if (
                            not c.get("http://127.0.0.1:18580/internal/concurrency")
                            .raise_for_status()
                            .json()["global"]
                        ):
                            ensure(time.monotonic() - start < 30, "drain")
                            return
            time.sleep(0.15)
        raise Halt("drain timeout")

    def confirm(self, n, row):
        nonce = secrets.token_hex(3)
        self.drain()
        self.emit(dict(event="prompt", batch=n, nonce=nonce, row=row))
        while True:
            self.m.g.guard(False)
            ensure(
                self.snapshot()["idle"] and time.monotonic() - self.beat < 7, "not idle"
            )
            try:
                msg = self.q.get(timeout=0.25)
            except queue.Empty:
                continue
            ensure(msg == f"GO {n} {nonce}", "no manual release")
            self.drain()
            return f"GO {n}"

    def finish(self):
        try:
            self.drain()
        except Exception:
            self.emit(dict(event="drain_unconfirmed"))
        self.m.done.set()
        self.m.thread.join(8)
        self.emit(
            dict(
                event="last",
                samples=self.m.n,
                monitor_error=getattr(self.m, "error", None),
            )
        )
