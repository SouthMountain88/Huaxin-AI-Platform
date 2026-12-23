"""Lab-only queue and upstream event probes. No prompt or image data."""

import time
from contextvars import ContextVar, copy_context
from unittest.mock import patch


def instrument(stack, gate, emit):
    from app.gateway import attachments, decode, main, meter

    current = ContextVar("request_id", default=None)

    def log(phase, **detail):
        emit(
            {
                "event": "image_probe",
                "phase": phase,
                "rid": current.get(),
                "batch": gate.batch,
                "utc": time.time(),
                "mono": time.monotonic(),
                **detail,
            }
        )

    checked = decode.checked

    async def check(rt, request, *args):
        token = current.set(str(request.state.request_id))
        try:
            return await checked(rt, request, *args)
        finally:
            current.reset(token)

    stack.enter_context(patch.object(decode, "checked", check))

    init = decode.DecodeQueue.__init__

    def initialize(q, *a, **kw):
        init(q, *a, **kw)
        sem = q.sem
        take, give = sem.acquire, sem.release
        active = 0

        async def acquire():
            nonlocal active
            t = time.monotonic()
            log("enter", active=active, waiting=q.count, queued_bytes=q.size)
            result = await take()
            active += 1
            log("slot", active=active, wait_ms=1000 * (time.monotonic() - t))
            return result

        def release():
            nonlocal active
            give()
            active -= 1
            log("free", active=active, waiting=q.count, queued_bytes=q.size)

        sem.acquire = acquire
        sem.release = release

    stack.enter_context(patch.object(decode.DecodeQueue, "__init__", initialize))
    run = decode.DecodeQueue.run

    async def queued(q, size, job, cancel):
        ctx = copy_context()
        start = time.monotonic()
        try:
            return await run(q, size, lambda: ctx.run(job), cancel)
        except decode.Reject as e:
            log("reject", reason=e.code, elapsed_ms=1000 * (time.monotonic() - start))
            raise

    stack.enter_context(patch.object(decode.DecodeQueue, "run", queued))
    worker = attachments.worker

    def process(name, raw, cancel, native=False):
        if not current.get():
            return worker(name, raw, cancel, native)
        t = time.monotonic()
        status = "failure"
        try:
            result = worker(name, raw, cancel, native)
            status = "ok"
            return result
        except ValueError as exc:
            if cancel.is_set():
                status = "cancelled"
            elif "超时" in str(exc):
                status = "timeout"
            raise
        finally:
            log(
                "worker",
                status=status,
                images=len(name) if isinstance(name, list) else 1,
                decode_ms=1000 * (time.monotonic() - t),
            )

    stack.enter_context(patch.object(attachments, "worker", process))

    pump = main.Exchange.pump

    async def upstream(exchange, *args):
        token = current.set(str(exchange.rid))
        try:
            log("send_start")
            return await pump(exchange, *args)
        finally:
            current.reset(token)

    stack.enter_context(patch.object(main.Exchange, "pump", upstream))
    original = meter.Meter.text

    def text(m, delta, elapsed):
        prev = m.ttft
        original(m, delta, elapsed)
        if prev is None and m.ttft is not None and current.get():
            log("visible")

    stack.enter_context(patch.object(meter.Meter, "text", text))
