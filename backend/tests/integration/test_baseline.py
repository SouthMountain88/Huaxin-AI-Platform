"""Local CLI, stage boundaries and account isolation."""

import secrets
from functools import partial

import pytest
from sqlalchemy import select

import manage
from app.core.security import verify_password
from app.db.models import AuditLog, User, UserModelPermission


def test_local_bootstrap_once(db, client, monkeypatch, capsys, password):
    # Run the real CLI logic within the parent test transaction.
    monkeypatch.setattr(manage, "get_engine", db.get_bind)
    monkeypatch.setattr(
        manage, "Session", partial(manage.Session, join_transaction_mode="create_savepoint")
    )
    monkeypatch.setattr(manage, "getpass", lambda prompt: password)
    name = "hx" + secrets.token_hex(4)
    manage.bootstrap(name.upper(), "初始管理员")
    with pytest.raises(SystemExit, match="拒绝重复引导"):
        manage.bootstrap(name, "再次引导")
    user = db.scalar(select(User).where(User.username == name))
    assert user.role == "admin" and user.must_change_password
    assert verify_password(user.password_hash, password)
    assert password not in capsys.readouterr().out
    assert db.scalar(select(AuditLog.id).where(AuditLog.action == "admin.bootstrap"))
    result = client.post("/api/v1/auth/login", json={"username": name, "password": password})
    assert result.status_code == 200 and result.json()["user"]["must_change_password"]
    assert client.get("/api/v1/admin/dashboard").status_code == 403


def test_own_grants_only(db, employee_client, employee, admin):
    db.add(UserModelPermission(user_id=admin.id, model_id="qwen3.8-27b"))
    db.commit()
    profile = employee_client.get("/api/v1/me").json()
    assert profile["id"] == str(employee.id) and profile["model_ids"] == []
    assert profile["effective_quota"]["max_concurrency"] == 2
    assert employee_client.get(f"/api/v1/me?user_id={admin.id}").status_code == 422
    assert employee_client.get(f"/api/v1/admin/users/{admin.id}").status_code == 403


def test_management_process_has_no_inference_or_anonymous_issuance(client):
    assert client.get("/internal/live").json() == {"status": "ok"}
    assert client.get("/internal/ready").json() == {"status": "ready"}
    for path in ("/v1/chat/completions", "/v1/embeddings", "/v1/rerank"):
        assert client.post(path).status_code == 404
    assert client.post("/api/v1/admin/api-keys").status_code == 401


def test_rejected_body_excludes_values_and_extra_names(client, password):
    bad = client.post(
        "/api/v1/auth/login", json={"username": "", "password": password, password: "unsafe"}
    )
    assert bad.status_code == 422 and password not in bad.text and "unsafe" not in bad.text
    assert "body.username" in bad.json()["fields"]
    assert bad.headers["x-request-id"] == bad.json()["request_id"]


def test_admin_policy_limits(admin_client):
    path = "/api/v1/admin/settings"
    current = admin_client.get(path).json()
    for change in [{"gpu_sample_interval_seconds": 8}, {"global_max_concurrency": 1}]:
        assert (
            admin_client.patch(
                path, json=change, headers={"If-Match": str(current["version"])}
            ).status_code
            == 422
        )
    assert admin_client.get(path).json() == current


def test_service_account_cannot_log_in(db, client, password):
    service = User(
        username="svc_" + secrets.token_hex(5), display_name="服务账号", account_type="service"
    )
    db.add(service)
    db.commit()
    r = client.post("/api/v1/auth/login", json={"username": service.username, "password": password})
    assert r.status_code == 401 and r.json()["code"] == "invalid_credentials"
