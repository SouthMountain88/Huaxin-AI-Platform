"""Offline rehearsal only. Requires a network-disabled container, no host mounts."""

import json
import os
import socket
import sys
import time
from contextlib import ExitStack
from pathlib import Path

import httpx
from sqlalchemy import text

from phase5 import rc2
from phase5.linux_lab import environment, restore, service
from phase5.rc2_web import SITE, history, login, sdk, upload
from scripts.rc2_ocr import samples


def fake_models(stack):
    from fastapi import Request

    from app.gateway.meter import tokens
    from app.gateway.mock import app, infer

    @app.post("/tokenize")
    async def count(request: Request):
        b = await request.json()
        return {
            "max_model_len": 16384,
            "count": 1 + sum(2 + tokens(m["content"]) for m in b["messages"]),
        }

    @app.post("/v1/chat/completions")
    @app.post("/v1/embeddings")
    @app.post("/rerank")
    async def forward(request: Request):
        name = {"/v1/chat/completions": "chat", "/v1/embeddings": "embed", "/rerank": "rank"}[
            request.scope["path"]
        ]
        request.scope["path"] = "/offline/" + name
        return await infer(name, request)

    for port in [8010, 8001, 8002]:
        stack.enter_context(service(app, port))


def checks(root, gate, engine, keys, accounts):
    metric = {"environment": "Linux local offline, all upstreams synthetic", "real_calls": 0}
    with httpx.Client(trust_env=False, timeout=15) as c:
        for port in (18580, 18582):
            ok = c.get(f"http://127.0.0.1:{port}/internal/ready")
            assert ok.status_code == 200
        ui = c.get(SITE + "/workspace/chat")
        assert (
            ui.status_code == 200
            and "assets/" in ui.text
            and ui.headers["x-test-revision"] == "P5-F3-RC2"
        )
        metric["nginx"] = ui.headers["server"]
        assert c.get(SITE + "/internal/ready").status_code == 404
    gate.open_batch(1)
    metric["H"] = sdk(keys[0])
    gate.close_batch(True)
    print("H", metric, flush=True)
    gate.open_batch(2)
    with httpx.Client(base_url=SITE, trust_env=False, headers={"Origin": SITE}, timeout=40) as c:
        login(c, accounts[1])
        metric["nginx_ocr"] = {
            name: upload(c, name, data)["parts"] for name, data in samples().items()
        }
    metric["E"] = history(accounts[0], (root / "E61.pdf").read_bytes())
    gate.close_batch(True)
    with engine.connect() as db:

        def counts(q):
            return list(db.execute(text(q)).one())

        metric["database"] = counts(
            "select current_setting('server_version'),version_num,(select count(*) from pg_tables where schemaname='public' and tablename!='alembic_version') from alembic_version"
        )
        metric["log"] = counts(
            "select count(*),count(distinct request_id),sum(total_tokens)::bigint from api_request_logs where status='succeeded'"
        )
        metric["daily"] = counts(
            "select sum(request_count)::bigint,sum(total_tokens)::bigint from usage_daily"
        )
        assert metric["daily"] == [7, metric["log"][2]] and metric["log"][:2] == [7, 7]
        metric["history"] = counts(
            "select (select count(*) from conversations),(select count(*) from conversation_messages),(select count(*) from conversation_attachments)"
        )
        assert metric["history"] == [1, 6, 1]
        metric["identities"] = counts(
            "select (select count(*) from users), (select count(distinct user_id) from api_keys)"
        )
        assert metric["identities"] == [35, 30]
    metric["counter"] = [gate.inference, gate.probes, gate.total]
    assert gate.inference == 7 and gate.probes >= 5
    with httpx.Client(trust_env=False) as c:
        assert c.get("http://127.0.0.1:18580/internal/concurrency").json()["global"] == 0
    return metric


def run():
    if (
        [n for i, n in socket.if_nameindex()] != ["lo"]
        or not Path("/.dockerenv").exists()
        or sys.platform != "linux"
        or os.geteuid() == 0
        or Path.cwd() != Path("/tmp/hx")
    ):
        raise SystemExit("Require the dedicated offline container")
    os.environ["HX_ENV"] = "phase5_real"
    root = Path.cwd()
    rc2.START, rc2.END = time.time() - 1, time.time() + 4000
    rc2.ROWS = tuple(row for row in rc2.ROWS if row[0] in ("H", "E") and row[1] == 1)

    def synthetic():
        return {
            "authorized": True,
            "idle_window": True,
            "healthy": True,
            "gpu3_idle": True,
            "preemptions_delta": 0,
            "temperatures": [41] * 4,
            "waiting_growth_seconds": 0,
            "kv_peak": 0.1,
            "sample_time": time.time(),
        }

    gate = rc2.Interlock(root, synthetic)
    with ExitStack() as stack:
        fake_models(stack)
        with environment(root, gate) as args:
            metric = checks(root, gate, *args)
            import secrets

            secret = secrets.token_urlsafe(20)
            with httpx.Client(trust_env=False) as c:
                result = c.post(
                    "http://127.0.0.1:18582/api/v1/auth/register",
                    headers={"Origin": SITE},
                    json={
                        "display_name": "Offline Test",
                        "username": "rc3.restore",
                        "employee_no": "R003",
                        "password": secret,
                        "confirm_password": secret,
                    },
                )
                assert result.status_code == 201
            restore(root)
            metric["registration_restored"] = True
            metric["restore"] = "6 messages and SHA-256 of parsed attachment verified"
    return metric


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False))
