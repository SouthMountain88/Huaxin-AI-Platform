import asyncio
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from sqlalchemy import select

from app.core.config import get_settings
from app.core.model_config import load_model_config
from app.db.models import SystemSettings
from app.db.session import get_engine

from . import hardware, history

SOCKET = "/run/huaxin-monitor/collector.sock"
PORT = 18465


async def probe(client, base, model):
    at = datetime.now(UTC)
    try:
        response = await client.get(base, timeout=2)
        status = "healthy" if response.status_code == 200 else "unavailable"
    except httpx.TimeoutException:
        status = "timeout"
    except httpx.HTTPError:
        status = "unavailable"
    return model, {"status": status, "at": at}


async def health(mode):
    specs = load_model_config().models
    if mode == "local":
        return {s.model_id: {"status": "unchecked", "at": None} for s in specs}
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
        urls = {s.model_id: s.upstream_base_url + s.health_path for s in specs}
        if mode == "server":
            urls = {
                key: f"http://127.0.0.1:{port}/health"
                for key, port in (
                    ("qwen3.8-27b", 8010),
                    ("qwen3-embedding-4b", 8001),
                    ("qwen3-reranker-0.6b", 8002),
                )
            }
        return dict(await asyncio.gather(*(probe(client, url, k) for k, url in urls.items())))


class Collector:
    def __init__(self, mode, engine, mount):
        self.mode = mode
        self.engine = engine
        self.mount = mount
        self.interval = 5
        self.pending = {}
        self.last = {}
        self.executor = ThreadPoolExecutor(max_workers=3)
        self.busy = {}
        self.snapshot = {
            "mode": mode,
            "cards": [],
            "host": None,
            "health": {},
            "status": "empty",
            "interval": 5,
            "version": None,
            "persist": "pending",
            "at": None,
            "dropped": 0,
        }

    async def bounded(self, key, fn):
        old = self.busy.get(key)
        if old and not old.done():
            return None
        task = self.busy[key] = self.executor.submit(fn)
        try:
            return await asyncio.wait_for(asyncio.wrap_future(task), min(3, self.interval * 0.8))
        except Exception:  # noqa: BLE001 - isolated failure boundary
            return None

    def capture(self, at, host, cards, count, checks):
        minute = at.replace(second=0, microsecond=0)
        missing = (
            not host
            or not cards
            or count != len(cards or [])
            or (self.mode != "local" and count != 4)
        )
        current = {}
        for row in ([host] if host else []) + (cards or []):
            uid = row.get("gpu_uuid")
            if uid in current:
                continue
            if any(v is None for v in row.values()):
                missing = True
            current[uid] = {**row, "at": at}
            self.pending.setdefault((minute, uid), []).append(row)
        indices = {r["gpu_index"] for uid, r in current.items() if uid}
        for uid, previous in list(self.last.items()):
            if uid and uid not in current and previous["gpu_index"] in indices:
                del self.last[uid]
        self.last.update(current)
        for uid in list(self.last):
            if uid not in current:
                self.last[uid] = {**self.last[uid], "stale": True}
        self.snapshot.update(
            at=at,
            interval=self.interval,
            health=checks,
            host=self.last.get(None),
            cards=[r for uid, r in self.last.items() if uid],
            gpu_count=count,
            status="empty" if not current else "partial" if missing else "ok",
        )
        for key in list(self.pending):
            if (minute - key[0]).total_seconds() > 3600:
                self.snapshot["dropped"] += 1
                del self.pending[key]

    def persist(self, closed):
        if closed:
            history.commit(self.engine, closed, self.mode)
        with self.engine.connect() as c:
            return tuple(
                c.execute(
                    select(SystemSettings.gpu_sample_interval_seconds, SystemSettings.version)
                ).one()
            )

    async def tick(self):
        checks = asyncio.create_task(health(self.mode))
        if self.mode == "mock":
            host, cards = hardware.simulated(time.time())
            count = len(cards)
        else:
            host, devices = await asyncio.gather(
                self.bounded("cpu", lambda: hardware.host(self.mount)),
                self.bounded("gpu", hardware.devices),
            )
            cards, count = devices or ([], None)
        at = datetime.now(UTC)
        self.capture(at, host, cards, count, await checks)
        closed = {
            k: v for k, v in self.pending.items() if k[0] < at.replace(second=0, microsecond=0)
        }
        result = await self.bounded("db", lambda: self.persist(closed))
        if result:
            self.interval, version = result
            for k in closed:
                self.pending.pop(k, None)
            self.snapshot.update(persist="ok", version=version, interval=self.interval)
        else:
            self.snapshot["persist"] = "failed"

    async def run(self):
        while True:
            start = time.monotonic()
            try:
                await self.tick()
            except Exception:  # noqa: BLE001 - isolated failure boundary
                self.snapshot["status"] = "error"
            await asyncio.sleep(max(0.2, self.interval - (time.monotonic() - start)))


def build(collector):
    @asynccontextmanager
    async def lifecycle(app):
        task = asyncio.create_task(collector.run())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            collector.executor.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(lifespan=lifecycle, docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/internal/{name}")
    def read(name: str, request: Request):
        if (
            request.client and request.client.host not in ("127.0.0.1", "::1", "testclient", "")
        ) or any(
            k in request.headers
            for k in ("authorization", "origin", "cookie", "forwarded", "x-forwarded-for")
        ):
            raise HTTPException(404)
        if request.headers.get("host") not in ("127.0.0.1:" + str(PORT), "localhost", "testserver"):
            raise HTTPException(404)
        if name == "snapshot":
            return collector.snapshot
        if name == "live":
            return {"status": "ok"}
        if name == "ready":
            at = collector.snapshot["at"]
            if (
                not at
                or (datetime.now(UTC) - at).total_seconds() > collector.interval * 3
                or collector.snapshot["persist"] != "ok"
            ):
                raise HTTPException(503)
            return {"status": "ready"}
        raise HTTPException(404)

    return app


if __name__ == "__main__":
    import uvicorn

    cfg = get_settings()
    if cfg.monitor_mode == "server" and (not sys.platform.startswith("linux") or cfg.env == "test"):
        raise SystemExit("Server collector requires Linux and a separate approved environment")
    mount = "/data" if cfg.monitor_mode == "server" else cfg.monitor_disk or Path.cwd().anchor
    instance = build(Collector(cfg.monitor_mode, get_engine(), mount))
    options = {"host": "127.0.0.1", "port": PORT}
    if sys.platform.startswith("linux"):
        import socket

        os.umask(0o007)
        sock = socket.socket(socket.AF_UNIX)
        sock.bind(SOCKET)
        os.chmod(SOCKET, 0o660)
        try:
            asyncio.run(
                uvicorn.Server(
                    uvicorn.Config(instance, proxy_headers=False, access_log=False)
                ).serve(sockets=[sock])
            )
        finally:
            Path(SOCKET).unlink(missing_ok=True)
    else:
        uvicorn.run(instance, **options, proxy_headers=False, access_log=False)
