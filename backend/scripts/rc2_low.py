"""Attended pre-window compatibility only. Has no high concurrency entry point."""

import json
import os
import signal
import sys
import threading
import time
import traceback
from pathlib import Path

from sqlalchemy import text

from phase5.linux_lab import environment
from phase5.rc2 import START, LowFrequency
from phase5.rc2_watch import Monitor
from phase5.rc2_web import history, sdk
from scripts.rc2_ocr import run as ocr


def emit(**values):
    print(json.dumps(values, ensure_ascii=True), flush=True)


def calibrate(gate):
    from app.core.config import get_settings
    from app.gateway.protocol import Reject, prompt_count
    from phase5.plan import cases

    spec = get_settings().catalogue.models[0]
    _, medium = next(cases("B", 0))
    outcomes = {}
    for label, messages in [
        ("B", medium["messages"]),
        *[(str(n), [{"role": "user", "content": "你" * n}]) for n in (16000, 16370, 16371)],
    ]:
        try:
            tokens, method = prompt_count(
                spec,
                {
                    "model": spec.model_id,
                    "messages": messages,
                    "chat_template_kwargs": {"enable_thinking": False},
                },
            )
        except Reject as exc:
            if exc.code != "template_rejected" or label not in ("16370", "16371"):
                raise
            outcomes[label] = {"template_rejected": True}
            continue
        if method != "upstream_template":
            raise RuntimeError("template mismatch")
        outcomes[label] = {"input": tokens, "remaining": 16384 - tokens}
    emit(phase="calibration", templates=outcomes, charged=gate.probes)


def low(root):
    if (
        os.environ.pop("HX_RC2_ATTENDED", "") != "H_E1"
        or not START - 16 * 3600 <= time.time() < START
    ):
        raise RuntimeError("not in attended low-frequency session")
    os.environ["HX_ENV"] = "phase5_real"
    supervisor = os.getppid()

    def attended():
        return os.getppid() == supervisor and not (root / "stop").exists()

    gate = LowFrequency(root, lambda: watch())
    summary = {}
    try:
        with environment(root, gate) as (engine, keys, accounts):
            emit(phase="ready", tables=17, head="20261220_0003", ocr=ocr())
            watch = Monitor(root, engine, attended)
            watch.thread.start()
            try:
                watch.drain()
                emit(phase="health", state=watch.latest)

                def supervise():
                    while not watch.done.wait(0.4):
                        try:
                            if not attended() or watch.bad.is_set():
                                raise RuntimeError("lost monitor")
                            if not gate.paused:
                                gate.guard()
                        except Exception:  # noqa: BLE001 - any monitor failure halts this session
                            gate.paused = True
                            os.kill(os.getpid(), signal.SIGINT)
                            return

                threading.Thread(target=supervise, daemon=True).start()
                gate.open_batch(1)
                calibrate(gate)
                values = sdk(keys[0])
                gate.close_batch(watch.drain())
                with engine.connect() as conn:
                    bills = (
                        conn.execute(
                            text(
                                "select total_tokens from api_request_logs where status='succeeded' and token_source='actual' order by created_at"
                            )
                        )
                        .scalars()
                        .all()
                    )
                    if bills != values:
                        raise RuntimeError("H usage")
                emit(phase="H", usage=values, issued=gate.total)
                gate.open_batch(gate.next_number())
                events = history(accounts[0], (root / "E61.pdf").read_bytes())
                gate.close_batch(watch.drain())
                emit(phase="E1", events=events)
                values.extend(x["tokens"] for x in events)
                with engine.connect() as conn:
                    rows = [
                        dict(r)
                        for r in conn.execute(
                            text(
                                "select request_id::text,model_id,status,token_source,input_tokens,output_tokens,"
                                "total_tokens,latency_ms,ttft_ms from api_request_logs order by created_at"
                            )
                        ).mappings()
                    ]
                    daily = list(
                        conn.execute(
                            text(
                                "select sum(request_count)::bigint,sum(total_tokens)::bigint from usage_daily"
                            )
                        ).one()
                    )
                    if (
                        len(rows) != 7
                        or len({x["request_id"] for x in rows}) != 7
                        or any(
                            x["status"] != "succeeded" or x["token_source"] != "actual"
                            for x in rows
                        )
                        or [x["total_tokens"] for x in rows] != values
                        or daily != [7, sum(values)]
                        or not all(
                            x["matched"]
                            and x["method"] == "upstream_template"
                            and x["template"] == r["input_tokens"]
                            for x, r in zip(events, rows[4:], strict=True)
                        )
                    ):
                        raise RuntimeError("reconciliation")
                    summary.update(rows=rows, daily=daily)
                from phase5.linux_lab import restore

                restore(root)
                summary.update(restore=True)
            finally:
                watch.done.set()
                watch.thread.join(8)
                emit(
                    samples=watch.n, monitor_error=getattr(watch, "error", None), last=watch.latest
                )
    finally:
        emit(
            phase="usage",
            inference=gate.inference,
            tokenize=gate.probes,
            calls=gate.total,
            batch=gate.batch,
        )
    emit(phase="settled", **summary)


if __name__ == "__main__":
    try:
        low(Path.cwd())
    except Exception as exc:  # noqa: BLE001 - fail closed without disclosing credentials
        emit(
            stopped=type(exc).__name__,
            trace=[
                (Path(f.filename).name, f.lineno)
                for f in traceback.extract_tb(exc.__traceback__)[-6:]
            ],
        )
        sys.exit(1)
