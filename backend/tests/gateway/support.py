import secrets
import socket
import threading
import time
from contextlib import contextmanager
from datetime import timedelta

import httpx
import uvicorn
from sqlalchemy.orm import Session

from app.control.shared import now
from app.core.security import digest, hasher
from app.db.models import ApiKey, ApiKeyPermission, User, UserModelPermission

LLM = "qwen3.8-27b"
EMB = "qwen3-embedding-4b"
RANK = "qwen3-reranker-0.6b"
CHAT = "/v1/chat/completions"
VEC = "/v1/embeddings"
SORT = "/v1/rerank"
BODY = {"model": LLM, "messages": [{"role": "user", "content": "ab"}]}
EMBED = {"model": EMB, "input": ["a", "b"]}
RERANK = {"model": RANK, "query": "th", "documents": ["a", "b", "c"], "top_n": 2}
BASE = "http://127.0.0.1:18280"
CONTROL = "http://127.0.0.1:18282"


@contextmanager
def server(app, port):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", port))
        sock.listen()
        srv = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=port,
                access_log=False,
                log_level="warning",
                proxy_headers=False,
                timeout_graceful_shutdown=5,
                ws="none",
            )
        )
        t = threading.Thread(target=srv.run, kwargs={"sockets": [sock]}, daemon=True)
        t.start()
        try:
            for _ in range(600):
                if srv.started:
                    break
                if not t.is_alive():
                    raise RuntimeError("isolated service failed to start")
                time.sleep(0.025)
            assert srv.started
            yield srv
        finally:
            srv.should_exit = True
            t.join(12)
            assert not t.is_alive()


def add_key(db, uid, models):
    secret = "hx_" + secrets.token_urlsafe(32)
    k = ApiKey(
        user_id=uid,
        key_digest=digest(secret),
        key_prefix=secret[:11],
        name="test",
        expires_at=now() + timedelta(days=1),
    )
    db.add(k)
    db.flush()
    db.add_all(ApiKeyPermission(api_key_id=k.id, model_id=m) for m in models)
    return k.id, {"Authorization": "Bearer " + secret}


def seed(engine, role="developer", models=(LLM, EMB, RANK), password=None):
    with Session(engine) as db, db.begin():
        user = User(
            username="hx" + secrets.token_hex(8),
            role=role,
            display_name="验收",
            account_type="person" if role else "service",
            password_hash=hasher.hash(password) if password else None,
        )
        db.add(user)
        db.flush()
        db.add_all(UserModelPermission(user_id=user.id, model_id=m) for m in models)
        kid, h = add_key(db, user.id, models)
        return user.id, kid, h, user.username


def client():
    return httpx.Client(base_url=BASE, trust_env=False, timeout=25)
