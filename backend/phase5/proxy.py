"""Exercise only the remapped Windows fixture, with our own Docker Desktop nginx."""

import json
import os
import socket
import subprocess
import time
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import UsageDaily
from app.db.session import get_db
from app.gateway import main, mock
from app.main import app
from tests.gateway.support import BASE, BODY, CHAT, server
from tests.gateway.test_access import login
from tests.gateway.test_budget import wait_for
from tests.gateway.test_protocol import record
from tests.isolation import isolated

URL = "http://127.0.0.1:18381"
CONF = "/tmp/phase5.conf"


def docker(*args, stdin=None):
    return (
        subprocess.run(["docker", *args], check=True, capture_output=True, input=stdin, timeout=35)
        .stdout.decode()
        .strip()
    )


@contextmanager
def proxy(source):
    if os.getenv("DOCKER_HOST") or not docker(
        "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"
    ).startswith("npipe://"):
        raise RuntimeError("Require Docker Desktop local engine")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 18381))
    name = "hx-p5-proxy-" + uuid4().hex
    backup = source.replace("Revision candidate", "Revision baseline")

    def reload_config(data):
        docker("exec", "-i", name, "sh", "-c", "cat > /tmp/phase5.conf", stdin=data.encode())
        docker("exec", name, "nginx", "-t", "-c", CONF)
        docker("exec", name, "nginx", "-s", "reload", "-c", CONF)

    try:
        docker(
            "run",
            "--rm",
            "-d",
            "--pull",
            "never",
            "--name",
            name,
            "-p",
            "127.0.0.1:18381:8080",
            "--entrypoint",
            "sh",
            "nginx:1.27-alpine",
            "-c",
            'printf "%s" "$1" > /tmp/phase5.conf && exec nginx -c /tmp/phase5.conf -g "daemon off;"',
            "runner",
            backup,
        )

        def match(revision):
            try:
                with httpx.Client(trust_env=False, timeout=2) as client:
                    r = client.get(URL + "/internal/ready")
                    return r.status_code == 404 and r.headers.get("x-test-revision") == revision
            except httpx.HTTPError:
                return False

        wait_for(lambda: match("baseline"))
        reload_config(source)
        wait_for(lambda: match("candidate"))
        try:
            yield
        finally:
            reload_config(backup)
            wait_for(lambda: match("baseline"))
    finally:
        if docker("ps", "-q", "--filter", "name=^/" + name + "$"):
            docker("stop", "--time", "5", name)
        assert not docker("ps", "-q", "--filter", "name=^/" + name + "$")


def run(engine):
    c, uid, _, bearer = login(engine, "employee")
    data = BODY | {
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": False},
        "max_tokens": 1024,
    }
    web = "/api/v1/playground/chat/completions"
    result = {}
    with closing(c), httpx.Client(trust_env=False, timeout=15) as raw:
        assert raw.get(URL + "/internal/concurrency").status_code == 404
        assert c.get(URL + "/api/v1/me/models").status_code == 200
        assert raw.get(URL + "/v1/models", headers=bearer).status_code == 200
        assert raw.get(URL + "/v1/models").status_code == 401
        assert raw.post(URL + CHAT, content=b"x" * 131073).status_code == 413
        for label, path in (
            ("A", "http://127.0.0.1:18210/offline/chat"),
            ("B", BASE + web),
            ("C", URL + web),
            ("abort", URL + web),
        ):
            start = time.perf_counter()
            first = None
            usage = []
            done = 0
            chunks = 0
            with (raw if label == "A" else c).stream(
                "POST", path, json=data, headers={"x-hx-workspace": "chat"}
            ) as response:
                assert response.status_code == 200, (label, response.status_code)
                for line in response.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    if line.strip() == "data: [DONE]":
                        done += 1
                        continue
                    obj = json.loads(line[5:])
                    if obj.get("usage"):
                        usage.append(obj["usage"]["total_tokens"])
                    if obj.get("choices") and obj["choices"][0]["delta"].get("content"):
                        chunks += 1
                        first = first or time.perf_counter()
                        if label == "abort":
                            break
            end = time.perf_counter()
            assert first
            if label != "abort":
                assert response.num_bytes_downloaded > 131072
                assert end - first > 1.5 and len(usage) == done == 1 and chunks >= 20
            result[label] = {
                "ttft_ms": round(1000 * (first - start), 1),
                "elapsed_ms": round(1000 * (end - start), 1),
                "chunks": chunks,
                "wire_bytes": response.num_bytes_downloaded,
                "usage": usage,
                "done": done,
            }
            if label != "A":
                wait_for(lambda: record(engine, response).status != "in_progress")
                row = record(engine, response)
                result[label].update(status=row.status, request_id=str(row.request_id))
                if label == "abort":
                    assert row.status == "disconnected"
                else:
                    assert row.status == "succeeded" and row.total_tokens == usage[0]
            wait_for(lambda: mock.controls.open == 0)
            assert raw.get(BASE + "/internal/concurrency").json()["global"] == 0
        with Session(engine) as db:
            total = db.scalar(
                select(func.sum(UsageDaily.request_count)).where(UsageDaily.user_id == uid)
            )
            assert total == 3
        result["settlements"] = int(total)
        result["released"] = True
    return result


original_stream = mock.workspace_stream


async def long_stream(body, prompt):
    # A legal SSE comment pad makes the response larger than proxy buffers.
    async for part in original_stream(body, prompt):
        yield b":" + b"x" * 4096 + b"\n\n" + part


def main_test():
    if BASE != "http://127.0.0.1:18380":
        raise RuntimeError("Use phase3_regression.py PROXY")
    source = Path("phase5-nginx.conf").read_text(encoding="utf8")
    with isolated() as engine:

        def test_db():
            with Session(engine, expire_on_commit=False) as session:
                yield session

        app.dependency_overrides[get_db] = test_db
        try:
            with (
                patch.object(mock, "workspace_stream", long_stream),
                server(mock.app, 18210),
                server(main.build(engine), 18280),
                server(app, 18282),
                proxy(source),
            ):
                result = run(engine)
        finally:
            app.dependency_overrides.pop(get_db, None)
    result["rollback"] = "candidate to baseline; dedicated container stopped"
    target = Path(os.environ["HX_PHASE5_EVIDENCE"])
    target.mkdir(exist_ok=True, parents=True)
    (target / "proxy-mock.json").write_text(json.dumps(result, indent=2), encoding="utf8")
    print(json.dumps(result))


if __name__ == "__main__":
    main_test()
