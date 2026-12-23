"""Single-worker Gateway. PostgreSQL work is bounded and runs outside the asyncio loop."""

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from time import monotonic
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import ClientDisconnect

from app.control.shared import now
from app.core.config import get_settings
from app.core.model_config import load_model_config, validate_model_registry
from app.db.models import Model
from app.db.session import get_engine
from app.office import api as office

from . import admission, attachments, decode, ledger
from .budget import Budget
from .lease import Lease
from .protocol import Events, Reject, parse, require, validate

logger = logging.getLogger("uvicorn.error")
SAMPLES = {
    "llm": {"messages": [{"role": "user", "content": "OK"}], "max_tokens": 8},
    "embedding": {"input": "ok"},
    "reranker": {"query": "a", "documents": ["a"], "top_n": 1},
}
PATHS = ("/v1/chat/completions", "/v1/embeddings", "/v1/rerank")


def headers(rid):
    return {"X-Request-ID": str(rid), "Cache-Control": "no-store"}


def failure(rid, e):
    h = headers(rid)
    if e.retry:
        h["Retry-After"] = str(e.retry)
    return JSONResponse(
        {"error": {"code": e.code, "type": "gateway_error", "message": e.code, "param": e.layer}},
        status_code=e.status,
        headers=h,
    )


class Runtime:
    def __init__(self, engine, *, verification=False):
        self.engine = engine
        self.verification = verification
        # The separately accounted direct probes have their own budget. This
        # short-lived verification instance only accepts five serial calls.
        self.versions = {}
        self.verification_left = 5
        self.lease = Lease(engine, guard_port=18294 if verification else 18284)
        self.budget = Budget()
        self.decode = decode.DecodeQueue()
        self.files = attachments.Store()
        self.pending = {}
        self.ready = False

    def initialize(self):
        if self.verification:
            from app.core.phase2r import check_database, profile

            self.config = profile()
            check_database(self.engine)
        elif get_settings().env == "phase5_real":
            cfg = get_settings()
            cfg.verify(self.engine)
            self.config = cfg.catalogue
            self.lease = Lease(self.engine, guard_port=getattr(cfg, "trial_lease_port", 18584))
        else:
            if get_settings().env != "test":
                raise RuntimeError("Mock gateway requires the dedicated test database")
            self.config = load_model_config()
        with self.engine.connect() as c:
            if c.scalar(text("SELECT version_num FROM alembic_version")) != "20261221_0006":
                raise RuntimeError("Invalid migration version")
            validate_model_registry(self.config, c.execute(select(Model.__table__)).mappings())
        self.by_path = {m.endpoint: m for m in self.config.models}
        self.by_id = {m.model_id: m for m in self.config.models}
        self.lease.start()
        ledger.recover(self.engine)
        self.budget.restore(self.engine)

    async def settle(self, rid, values):
        try:
            await asyncio.to_thread(ledger.finish, self.engine, rid, values)
        except SQLAlchemyError:
            # A lost COMMIT reply is not proof of rollback. Re-query before retrying.
            logger.warning("settlement_unconfirmed request_id=%s", rid)
            try:
                if await asyncio.to_thread(ledger.lookup_status, self.engine, rid) == "in_progress":
                    await asyncio.to_thread(ledger.finish, self.engine, rid, values)
            except SQLAlchemyError:
                self.pending[rid] = values
                self.ready = False

    async def supervise(self):
        while True:
            await asyncio.sleep(1)
            if self.files.items:
                try:
                    await asyncio.to_thread(self.files.sweep, self.engine)
                except SQLAlchemyError:
                    logger.warning("attachment_session_check_unavailable")
            if not await asyncio.to_thread(self.lease.check):
                self.ready = False
                if hasattr(self, "office"):
                    await self.office.forget()
                logger.error("gateway ownership lost; restart required")
                return
            if hasattr(self, "office") and (self.office.running or self.office.waiting):
                try:
                    await self.office.check_sessions()
                except SQLAlchemyError:
                    logger.warning("office_session_check_unavailable")
            for rid, values in list(self.pending.items()):
                try:
                    status = await asyncio.to_thread(ledger.lookup_status, self.engine, rid)
                    if status == "in_progress":
                        await asyncio.to_thread(ledger.finish, self.engine, rid, values)
                    del self.pending[rid]
                except SQLAlchemyError:
                    break
            self.ready = not self.pending


async def read_input(request, spec, probe):
    require(
        not request.query_params
        and request.headers.get("content-encoding", "identity") == "identity"
    )
    maximum = spec.max_body_bytes if spec else 1024
    length = request.headers.get("content-length", "0")
    require(length.isascii() and length.isdigit() and len(length) <= 18)
    require(int(length) <= maximum, "payload_too_large", 413)
    buf = bytearray()
    async for chunk in request.stream():
        require(len(buf) + len(chunk) <= maximum, "payload_too_large", 413)
        buf.extend(chunk)
    request.state.body_size = len(buf)
    if probe:
        require(not buf or buf == b"{}")
        require(spec, "model_not_found", 404)
        return {"model": spec.model_id, **SAMPLES[spec.model_type]}
    require(
        request.headers.get("content-type", "").split(";")[0].strip().lower() == "application/json"
    )
    try:
        data = parse(buf)
    except (ValueError, RecursionError):
        raise Reject(400, "invalid_request") from None
    require(type(data) is dict)
    return data


async def disconnected(receive):
    while True:
        if (await receive())["type"] == "http.disconnect":
            return


class Exchange(Response):
    """Send incrementally. The finalizer owns the ticket even on disconnect or task cancellation."""

    def __init__(self, request, spec, channel, plan, ticket):
        super().__init__()
        self.request = request
        self.rt = request.app.state.gateway
        self.spec, self.channel, self.plan, self.ticket = spec, channel, plan, ticket
        self.workspace = (
            self.rt.config.profile == "local_mock"
            and channel == "playground"
            and request.headers.get("x-hx-workspace") == "chat"
        )
        self.analysis = plan.analysis
        self.partial = bool(self.analysis and self.analysis.cursor < self.analysis.calls - 1)
        self.notes = [] if self.partial or plan.thread else None
        self.trailing = None
        self.reason = None
        self.rid = plan.row.request_id
        self.start = monotonic()
        self.sent = False

    def elapsed(self):
        return round((monotonic() - self.start) * 1000)

    async def pump(self, scope, receive, send):
        spec = self.spec
        meter = self.plan.meter
        body = self.plan.body
        streaming = body.get("stream", False)
        timeout = httpx.Timeout(
            connect=spec.connect_timeout_seconds,
            read=spec.read_timeout_seconds,
            write=spec.read_timeout_seconds,
            pool=spec.connect_timeout_seconds,
        )
        if self.plan.thread:
            t = self.plan.thread
            h = headers(self.rid) | {
                "Content-Type": "text/event-stream",
                "X-Accel-Buffering": "no",
                "X-Conversation-ID": str(t.cid),
                "X-Bound-Files": ",".join(str(v[0]) for v in t.pending.values()),
                "X-History-Omitted": str(t.omitted),
            }
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(k.lower().encode(), v.encode()) for k, v in h.items()],
                }
            )
            self.sent = True
            await send(
                {"type": "http.response.body", "body": b": registered\n\n", "more_body": True}
            )

        async def trace(name, info):
            if name.endswith("send_request_body.complete"):
                event(self.request, "sent")

        async with self.rt.client.stream(
            "POST",
            spec.upstream_base_url + spec.upstream_path,
            json=body,
            extensions={"trace": trace},
            timeout=timeout,
            headers={
                **({"X-HX-Workspace": "chat"} if self.workspace else {}),
                "Accept-Encoding": "identity",
                "Accept": "text/event-stream" if streaming else "application/json",
            },
        ) as upstream:
            event(self.request, "response", http=upstream.status_code)
            require(upstream.status_code != 429, "upstream_rate_limit", 502)
            require(upstream.status_code == 200, "upstream_error", 502)
            media = upstream.headers.get("content-type", "").split(";")[0].strip().lower()
            require(
                media == ("text/event-stream" if streaming else "application/json"),
                "upstream_protocol",
                502,
            )
            require(
                upstream.headers.get("content-encoding", "identity") == "identity",
                "upstream_protocol",
                502,
            )
            total = 0
            buf = bytearray()
            events = Events(meter, self.notes)
            async for raw in upstream.aiter_raw():
                total += len(raw)
                require(total <= spec.max_response_bytes, "upstream_response_too_large", 502)
                if not streaming:
                    buf.extend(raw)
                    continue
                for block in events.feed(raw, self.elapsed()):
                    self.reason = events.reason
                    if not self.sent:
                        h = headers(self.rid) | {
                            "Content-Type": "text/event-stream",
                            "X-Accel-Buffering": "no",
                        }
                        await send(
                            {
                                "type": "http.response.start",
                                "status": 200,
                                "headers": [(k.lower().encode(), v.encode()) for k, v in h.items()],
                            }
                        )
                        self.sent = True
                    # SDK clients can close as soon as [DONE] arrives. Hold only
                    # that terminal event until the exchange has been settled.
                    if meter.done:
                        self.trailing = block
                        self.reason = events.reason
                    else:
                        await send({"type": "http.response.body", "body": block, "more_body": True})
                if meter.done:
                    break
            if streaming:
                require(meter.done, "incomplete_stream", 502)
            else:
                try:
                    result = await asyncio.to_thread(parse, buf)
                    await asyncio.to_thread(validate, spec, body, result, meter)
                except (ValueError, RecursionError, OverflowError):
                    raise Reject(502, "upstream_protocol") from None
                if self.channel == "probe":
                    return JSONResponse(
                        {"status": "ok", "request_id": str(self.rid), "elapsed_ms": self.elapsed()},
                        headers=headers(self.rid),
                    )
                return Response(
                    bytes(buf), media_type="application/json", headers=headers(self.rid)
                )

    async def __call__(self, scope, receive, send):
        watcher = asyncio.create_task(disconnected(receive))
        pump = asyncio.create_task(self.pump(scope, receive, send))
        status, error, response = "failed", Reject(502, "upstream_protocol"), None
        try:
            async with asyncio.timeout(self.plan.timeout):
                done, _ = await asyncio.wait([pump, watcher], return_when=asyncio.FIRST_COMPLETED)
                if watcher in done:
                    status, error = "disconnected", Reject(499, "client_disconnected")
                else:
                    response = pump.result()
                    status, error = "succeeded", None
        except (TimeoutError, httpx.TimeoutException):
            status, error = "timeout", Reject(504, "upstream_timeout")
        except Reject as exc:
            error = exc
        except httpx.HTTPError:
            error = Reject(502, "upstream_unavailable")
        except OSError:
            status, error = "disconnected", Reject(499, "client_disconnected")
        except asyncio.CancelledError:
            status, error = "disconnected", Reject(499, "cancelled")
            raise
        except Exception as exc:  # noqa: BLE001 - never expose raw exception details
            logger.error("upstream_failure request_id=%s class=%s", self.rid, type(exc).__name__)
        finally:
            watcher.cancel()
            pump.cancel()
            try:
                await asyncio.gather(watcher, pump, return_exceptions=True)
            finally:
                self.ticket.release()
            meter = self.plan.meter
            values = meter.values(status == "succeeded") | {
                "status": status,
                "finished_at": now(),
                "status_code": 200 if self.sent or not error else error.status,
                "error_type": error.code if error else None,
                "latency_ms": self.elapsed(),
                "ttft_ms": meter.ttft,
            }
            if self.plan.thread:
                bill = {
                    k: values.get(k)
                    for k in ("status", "total_tokens", "token_source", "latency_ms")
                }
                answer = "" if self.partial else "".join(self.notes).replace("\x00", "")
                values["_reply"] = (answer, self.reason, bill)
            await asyncio.shield(self.rt.settle(self.rid, values))
            event(
                self.request,
                "terminal",
                status=status,
                source=values["token_source"],
                pending=self.rid in self.rt.pending,
            )
            if error or (self.plan.thread and not self.rt.ready):
                self.trailing = None
            if self.partial:
                advanced = self.rt.files.advance(
                    self.analysis, values, "".join(self.notes), self.reason
                )
                if not advanced or not self.rt.ready:
                    self.trailing = None
        if status == "disconnected":
            return
        if self.sent:
            await send(
                {"type": "http.response.body", "body": self.trailing or b"", "more_body": False}
            )
        else:
            await (response or failure(self.rid, error))(scope, receive, send)


def event(request, stage, **fields):
    rid = str(request.state.request_id)
    logger.info("gateway request_id=%s stage=%s fields=%s", rid, stage, fields)
    hook = getattr(request.app.state.gateway, "trace_request", None)
    if hook:
        hook(request, stage, fields)


async def handle(request: Request):
    rt = request.app.state.gateway
    rid = request.state.request_id = uuid4()
    event(request, "received")
    path = request.url.path
    channel = (
        "probe"
        if path.startswith("/api/v1/admin/")
        else ("playground" if path.startswith("/api/") else "api_key")
    )
    spec = (
        rt.by_id.get(request.path_params.get("model_id"))
        if channel == "probe"
        else rt.by_path.get(path.replace("/api/v1/playground/", "/v1/"))
    )
    ticket = None
    try:
        require(rt.ready and await asyncio.to_thread(rt.lease.check), "admission_unavailable", 503)
        if request.method == "GET":
            ids = await asyncio.to_thread(admission.catalogue, rt.engine, request)
            return JSONResponse(
                {"object": "list", "data": [{"id": mid, "object": "model"} for mid in ids]},
                headers=headers(rid),
            )
        if rt.verification:
            require(channel == "api_key", "verification_key_only", 403)
            require(rt.verification_left > 0, "verification_limit", 429)
            rt.verification_left -= 1
        elif rt.config.profile == "phase5_real":
            require(channel != "probe", "probe_disabled", 403)
            get_settings().limit.submit()
        data, error = {}, None
        try:
            async with asyncio.timeout(10):
                data = await read_input(request, spec, channel == "probe")
        except ClientDisconnect:
            error = Reject(499, "client_disconnected")
        except Reject as e:
            error = e
        except TimeoutError:
            error = Reject(408, "body_timeout")
        plan = await decode.checked(rt, request, channel, spec, data, error, disconnected)
        try:
            if rt.config.profile == "phase5_real":
                await get_settings().limit.check(rt, spec, plan)
            ticket = await rt.budget.take(plan, rid)
        except Reject as exc:
            await asyncio.to_thread(admission.reject_plan, rt.engine, plan, exc)
            raise
        task = asyncio.create_task(
            asyncio.to_thread(admission.register, rt.engine, request, plan, rt.lease)
        )
        try:
            await asyncio.shield(task)
        except Reject:
            raise
        except (Exception, asyncio.CancelledError) as exc:
            await asyncio.gather(task, return_exceptions=True)
            values = ledger.Meter(spec.model_type).values(False) | {
                "status": "disconnected" if isinstance(exc, asyncio.CancelledError) else "failed",
                "finished_at": now(),
                "status_code": 499 if isinstance(exc, asyncio.CancelledError) else 503,
                "error_type": "cancelled"
                if isinstance(exc, asyncio.CancelledError)
                else "admission_unconfirmed",
            }
            try:
                if await asyncio.to_thread(ledger.lookup_status, rt.engine, rid) == "in_progress":
                    ticket.committed = True
                    await asyncio.shield(rt.settle(rid, values))
            except SQLAlchemyError:
                rt.ready = False
                rt.pending[rid] = values
                ticket.committed = True
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise Reject(503, "admission_unavailable") from None
        rt.versions.update(
            {"settings": plan.row.settings_version, spec.model_id: plan.row.model_version}
        )
        ticket.commit(plan.row.created_at)
        event(request, "registered")
        reply = Exchange(request, spec, channel, plan, ticket)
        ticket = None
        return reply
    except Reject as exc:
        event(request, "rejected", reason=exc.code, http=exc.status)
        if exc.status in (401, 403):
            logger.warning("access_denied request_id=%s code=%s", rid, exc.code)
        return failure(rid, exc)
    except asyncio.CancelledError:
        event(request, "cancelled")
        raise
    except Exception as exc:  # noqa: BLE001 - never expose raw exception details
        event(request, "interrupted", reason="admission_failure")
        logger.error("admission_failure request_id=%s class=%s", rid, type(exc).__name__)
        return failure(rid, Reject(503, "admission_unavailable"))
    finally:
        if ticket:
            ticket.release()


def build(engine=None, *, verification=False):
    if verification and engine is None:
        raise RuntimeError("Verification requires an explicit engine")

    @asynccontextmanager
    async def lifespan(app):
        rt = Runtime(engine or get_engine(), verification=verification)
        app.state.gateway = rt
        try:
            await asyncio.to_thread(rt.initialize)
            async with httpx.AsyncClient(
                trust_env=False,
                follow_redirects=False,
                limits=httpx.Limits(max_connections=64, max_keepalive_connections=32),
            ) as client:
                rt.client = client
                if not verification:
                    await office.initialize(rt)
                    rt.files.office_scheduler = rt.office
                rt.ready = True
                watcher = asyncio.create_task(rt.supervise())
                try:
                    yield
                finally:
                    rt.ready = False
                    if not verification:
                        await rt.office.forget()
                    watcher.cancel()
                    with suppress(asyncio.CancelledError):
                        await watcher
        finally:
            await asyncio.to_thread(rt.lease.close)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
    )
    app.include_router(attachments.router)
    if not verification:
        app.include_router(office.router)
    app.add_api_route("/v1/models", handle, methods=["GET"])
    for path in PATHS:
        app.add_api_route(path, handle, methods=["POST"])
        app.add_api_route(path.replace("/v1/", "/api/v1/playground/"), handle, methods=["POST"])
    app.add_api_route("/api/v1/admin/models/{model_id}/probe", handle, methods=["POST"])

    @app.get("/internal/{name}")
    async def internal(name: str, request: Request):
        rt = request.app.state.gateway
        if (
            not request.client
            or request.client.host not in ("127.0.0.1", "::1")
            or name not in ("live", "ready", "concurrency")
            or any(
                h in request.headers
                for h in ("authorization", "cookie", "x-forwarded-for", "forwarded", "origin")
            )
        ):
            return Response(status_code=404)
        if name == "live":
            return {"status": "ok"}
        if name == "concurrency":
            summary = rt.budget.summary()
            for model in rt.by_id:
                summary["model"].setdefault(model, 0)
            return summary | {
                "timestamp": now(),
                "versions": rt.versions,
                "profile": rt.config.profile,
            }
        if not rt.ready or not await asyncio.to_thread(rt.lease.check):
            return Response(status_code=503)
        return {"status": "ready", "profile": rt.config.profile}

    return app


app = build()
