import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from uuid import UUID

import httpx
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.control.shared import now
from app.core.config import get_settings
from app.db.models import ApiKey, AuditLog
from app.gateway.mock import controls

from .support import BASE, BODY, CHAT, CONTROL, LLM, seed
from .test_protocol import record


def login(engine, role="admin"):
    pwd = secrets.token_urlsafe(20)
    uid, kid, h, name = seed(engine, role, password=pwd)
    c = httpx.Client(
        base_url=CONTROL + "/api/v1/",
        headers={"Origin": get_settings().frontend_origin},
        trust_env=False,
    )
    result = c.post("auth/login", json={"username": name, "password": pwd})
    assert result.status_code == 200
    c.headers["X-CSRF-Token"] = result.json()["csrf_token"]
    return c, uid, kid, h


def test_login_grants_freeze_and_unfreeze_during_inference(inference):
    c, engine, _, _, _ = inference
    admin, *_ = login(engine)
    employee, uid, _, _ = login(engine, "employee")
    with closing(admin), closing(employee):
        data = employee.post("me/api-keys", json={"name": "本机", "model_ids": [LLM]}).json()
        key = data["id"]
        h = {"authorization": "Bearer " + data.pop("secret")}
        path = "admin/api-keys/" + key
        user = "admin/users/" + str(uid)
        assert [m["id"] for m in c.get("/v1/models", headers=h).json()["data"]] == [LLM]
        controls.mode = "delay"
        controls.delay = 1.5
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(c.post, CHAT, json=BODY, headers=h)
            for _ in range(200):
                if controls.active:
                    break
                time.sleep(0.01)
            assert controls.active
            assert admin.post(user + "/disable", headers={"If-Match": "1"}).status_code == 200
            assert employee.get("auth/session").status_code == 401
            assert c.post(CHAT, json=BODY, headers=h).status_code == 401
            assert admin.post(user + "/enable", headers={"If-Match": "2"}).status_code == 200
            assert c.get("/v1/models", headers=h).status_code == 401
            assert (
                admin.post(
                    path + "/unfreeze", json={"reason": "重启用"}, headers={"If-Match": "2"}
                ).status_code
                == 200
            )
            assert c.get("/v1/models", headers=h).status_code == 200
            assert future.result().status_code == 200
        assert admin.post(path + "/disable", headers={"If-Match": "3"}).status_code == 200
        assert c.get("/v1/models", headers=h).status_code == 401
        assert (
            admin.post(
                path + "/unfreeze", json={"reason": "测试"}, headers={"If-Match": "4"}
            ).status_code
            == 409
        )
        assert admin.delete(path, headers={"If-Match": "4"}).status_code == 200
        assert c.get("/v1/models", headers=h).status_code == 401


def test_expiry_and_envelope(inference):
    c, engine, _uid, kid, h = inference
    with Session(engine) as db, db.begin():
        db.execute(
            update(ApiKey)
            .where(ApiKey.id == kid)
            .values(expires_at=now() + timedelta(seconds=0.25))
        )
    time.sleep(0.35)
    assert c.get("/v1/models", headers=h).status_code == 401
    admin, *_ = login(engine)
    with closing(admin):
        assert (
            admin.patch(
                "admin/api-keys/" + str(kid),
                headers={"If-Match": "1"},
                json={"expires_at": (now() + timedelta(days=30)).isoformat()},
            ).status_code
            == 409
        )
    assert c.get("/v1/models", headers=list(h.items()) * 2).status_code == 401


def test_playground_reports_probe_and_service(inference):
    c, engine, _, other_kid, other = inference
    admin, _, _, _ = login(engine)
    employee, uid, _kid, h = login(engine, "employee")
    svc, _, service, _ = seed(engine, None)
    with closing(admin), closing(employee):
        chat = BASE + "/api/v1/playground/chat/completions"
        probe = BASE + "/api/v1/admin/models/" + LLM + "/probe"
        directory = employee.get("me/models")
        assert (
            directory.json()["total"] == 1
            and "upstream" not in directory.text
            and "/offline/" not in directory.text
        )
        assert employee.post(BASE + CHAT, json=BODY).status_code == 401
        assert employee.post(chat, json=BODY, headers={"X-CSRF-Token": ""}).status_code == 403
        assert employee.post(probe).status_code == 403
        assert admin.post(probe, json=BODY).status_code == 400
        r = admin.post(probe)
        assert r.status_code == 200 and "choices" not in r.json()
        with Session(engine) as db:
            assert (
                db.scalar(
                    select(AuditLog).where(AuditLog.request_id == UUID(r.headers["x-request-id"]))
                ).action
                == "model.probe"
            )
        r = employee.post(chat, json=BODY)
        assert r.status_code == 200 and "[DONE]" in r.text and "usage" in r.text
        assert record(engine, r).channel == "playground"
        assert record(engine, r).api_key_id is None
        from .support import EMBED, RERANK

        for endpoint, data in [("embeddings", EMBED), ("rerank", RERANK)]:
            sample = employee.post(BASE + "/api/v1/playground/" + endpoint, json=data)
            assert sample.status_code == 403 and record(engine, sample).status == "rejected"
            sample = admin.post(BASE + "/api/v1/playground/" + endpoint, json=data)
            assert sample.status_code == 200 and record(engine, sample).channel == "playground"
        rid = r.headers["x-request-id"]
        assert employee.get("me/requests/" + rid).json()["status"] == "succeeded"
        assert admin.get("admin/requests/" + rid).json()["user_id"] == str(uid)
        foreign = c.post(CHAT, json=BODY, headers=other)
        assert employee.get("me/requests/" + foreign.headers["x-request-id"]).status_code == 404
        assert employee.get("me/usage", params={"api_key_id": str(other_kid)}).status_code == 404
        assert employee.get("me/requests", params={"user_id": str(svc)}).status_code == 422
        assert employee.get("me/usage?group_by=user").status_code == 422
        assert c.post(CHAT, json=BODY, headers=h).status_code == 200
        assert c.post(CHAT, json=BODY, headers=service).status_code == 200
        result = employee.get("me/usage?period=month&group_by=channel&page_size=1")
        assert result.status_code == 200, result.text[:160]
        assert result.json()["total"] == 2 and len(result.json()["items"]) == 1
        row = employee.get("me/usage", params={"model_id": LLM}).json()["items"][0]
        assert (
            row["request_count"] == 2 and row["actual_tokens"] == "16" and row["p95_ms"] is not None
        )
        assert employee.get("me/requests").json()["total"] == 4
        assert len(employee.get("me/usage?group_by=key").json()["items"]) == 2
        result = admin.get("admin/usage", params={"user_id": str(svc), "group_by": "account_type"})
        assert result.json()["items"][0]["group"] == "service"
        assert admin.get("admin/requests", params={"user_id": str(svc)}).json()["total"] == 1
