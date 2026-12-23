"""Only kill the child we created. Never operate on a recorded PID or an occupied port."""

import re
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import httpx
import sqlalchemy as sa
import uvicorn
from sqlalchemy.orm import Session

from app.control import monitoring
from app.core.config import get_settings
from app.db.models import ApiRequestLog, UsageDaily
from app.gateway import main, mock
from app.monitor import service
from tests.gateway.support import BASE, BODY, CHAT, seed, server
from tests.gateway.test_budget import wait_for
from tests.isolation import isolated


def run_child(schema):
    cfg = get_settings()
    if cfg.env != "test" or not re.fullmatch(r"p2_[0-9a-f]{32}", schema):
        raise RuntimeError("Test schema required")
    db = sa.create_engine(
        cfg.database_url,
        hide_parameters=True,
        connect_args={"options": f"-c search_path={schema} -c timezone=UTC"},
    )
    with db.connect() as c:
        assert c.scalar(sa.text("select current_schema()")) == schema
    uvicorn.run(
        main.build(db),
        host="127.0.0.1",
        port=18280,
        proxy_headers=False,
        access_log=False,
        log_level="warning",
        ws="none",
    )


@contextmanager
def child(engine, c):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 18280))
    with engine.connect() as conn:
        schema = conn.scalar(sa.text("select current_schema()"))
    cmd = "import sys;sys.path.insert(0,'.');from tests.test_phase5_processes import run_child;run_child(sys.argv[1])"
    process = subprocess.Popen([sys.executable, "-I", "-B", "-c", cmd, schema])
    try:

        def ready():
            assert process.poll() is None
            try:
                return c.get("/internal/ready", timeout=0.5).status_code == 200
            except httpx.TransportError:
                return False

        wait_for(ready)
        yield
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=10)


def test_abrupt_gateway_exit_with_live_request():
    with (
        isolated() as db,
        server(mock.app, 18210),
        httpx.Client(base_url=BASE, trust_env=False, timeout=20) as c,
        ThreadPoolExecutor(1) as pool,
    ):
        uid, _, h, _ = seed(db)
        from threading import Event

        mock.controls.gate = Event()
        try:
            with child(db, c):
                future = pool.submit(c.post, CHAT, json=BODY, headers=h)
                wait_for(lambda: mock.controls.active == 1)
                with Session(db) as session:
                    rid = session.scalars(
                        sa.select(ApiRequestLog.request_id).filter_by(
                            user_id=uid, status="in_progress"
                        )
                    ).one()
        finally:
            mock.controls.gate.set()
        assert isinstance(future.exception(timeout=10), httpx.TransportError)
        wait_for(lambda: mock.controls.active == 0)
        mock.controls.gate = None
        with child(db, c):
            assert c.get("/internal/concurrency").json()["global"] == 0
            with Session(db) as session:
                r = session.get(ApiRequestLog, rid)
                assert (r.status, r.error_type, r.token_source) == (
                    "disconnected",
                    "gateway_restart",
                    "unknown",
                )
                assert r.total_tokens is None and r.reserved_tokens is None
                assert session.scalar(sa.select(sa.func.sum(UsageDaily.request_count))) == 1
            assert c.post(CHAT, json=BODY, headers=h).status_code == 200


def test_collector_unavailable_then_returns(monkeypatch):
    # On Linux use the same loopback fixture as Windows, never the machine's UDS.
    if sys.platform.startswith("linux"):
        from types import SimpleNamespace

        monkeypatch.setattr(monitoring, "sys", SimpleNamespace(platform="win32"))
    with isolated() as db, server(mock.app, 18210):
        stamps = []
        for _ in range(2):
            collector = service.Collector("mock", db, "/")
            with server(service.build(collector), service.PORT):
                wait_for(lambda collector=collector: collector.snapshot["at"] is not None)
                result = monitoring.fetch("snapshot")
                assert result["mode"] == "mock" and len(result["cards"]) == 4
                stamps.append(result["at"])
            assert monitoring.fetch("snapshot") is None
        assert stamps[1] > stamps[0]
