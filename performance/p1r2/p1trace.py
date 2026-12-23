"""Process-local observation for the private lab only. No text, images or credentials."""

import time
import uuid
from unittest.mock import patch

import httpx
import psutil


def install(stack, gate, emit, offline):
    from threading import Event, Thread

    from p1image import instrument

    from app.gateway import attachments, main

    instrument(stack, gate, emit)

    def trace(request, stage, fields):
        cid = request.headers.get("x-hx-trial", "")
        if len(cid) != 32 or not all(s in "abcdef0123456789" for s in cid):
            cid = None
        emit(
            dict(
                event="server",
                batch=gate.batch,
                utc=time.time(),
                cid=cid,
                rid=str(request.state.request_id),
                stage=stage,
                **fields,
            )
        )

    init = main.Runtime.initialize

    def initialize(rt):
        init(rt)
        rt.trace_request = trace

    stack.enter_context(patch.object(main.Runtime, "initialize", initialize))

    sync = httpx.Client.send
    aio = httpx.AsyncClient.send

    def charge(request):
        if request.method == "POST" and request.url.port in (8010, 8001, 8002):
            gate.guard()
        if request.method != "POST" or request.url.port not in (18580, 18581):
            return
        with gate.lock:
            gate.dispatch()
            if request.url.path.endswith(("/chat/completions", "/embeddings", "/rerank")):
                cid = request.headers.setdefault("x-hx-trial", uuid.uuid4().hex)
                gate.debit("gateway", cid)

    def response(request, response):
        if request.url.port in (18580, 18581, 8010, 8001, 8002) and request.method == "POST":
            code = response.status_code
            if code >= 500:
                gate.halted = True
            if code >= 400:
                gate.freeze(f"HTTP {code}")
        return response

    def send(client, request, **kwargs):
        charge(request)
        return response(request, sync(client, request, **kwargs))

    async def async_send(client, request, **kwargs):
        charge(request)
        return response(request, await aio(client, request, **kwargs))

    stack.enter_context(patch.object(httpx.Client, "send", send))
    stack.enter_context(patch.object(httpx.AsyncClient, "send", async_send))

    if offline:
        proc = psutil.Process()
        done = Event()

        def sample():
            while not done.wait(0.04):
                rss = []
                for child in proc.children():
                    try:
                        if "python" in child.name():
                            rss.append(child.memory_info().rss)
                    except psutil.Error:
                        pass
                if rss:
                    emit(
                        {
                            "event": "child",
                            "batch": gate.batch,
                            "n": len(rss),
                            "rss": sum(rss),
                            "largest": max(rss),
                        }
                    )

        t = Thread(target=sample, daemon=True)
        t.start()
        stack.callback(t.join, 1)
        stack.callback(done.set)
        original = attachments.worker

        def observed(*args, **kwargs):
            start = time.monotonic()
            try:
                return original(*args, **kwargs)
            finally:
                emit({"event": "decode", "batch": gate.batch, "seconds": time.monotonic() - start})

        stack.enter_context(patch.object(attachments, "worker", observed))
