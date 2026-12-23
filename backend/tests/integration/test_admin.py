"""Administrator authorization and state changes against the isolated application database."""

import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select

from app.db.models import ApiKey, AuditLog, QuotaPolicy, User, UserModelPermission, UserSession

ADMIN = "/api/v1/admin"
USERS = f"{ADMIN}/users"
SETTINGS = f"{ADMIN}/settings"
MODELS = {"qwen3.8-27b", "qwen3-embedding-4b", "qwen3-reranker-0.6b"}


def _match(version):
    return {"If-Match": str(version)}


def _new_user():
    return {
        "username": "admin_test_" + secrets.token_hex(6),
        "display_name": "集成测试员工",
        "account_type": "person",
        "role": "developer",
        "temporary_password": secrets.token_urlsafe(24),
        "model_ids": ["qwen3.8-27b"],
        "quota": {"rpm": 12, "max_input_bytes": 4096},
    }


def _audit_for(db, response, admin):
    event = db.scalars(
        select(AuditLog).where(AuditLog.request_id == UUID(response.headers["X-Request-ID"]))
    ).one()
    assert event.actor_id == admin.id
    assert event.result == "success"
    return event


def _test_key(user, **overrides):
    now = datetime.now(UTC)
    values = {
        "user_id": user.id,
        "name": "isolated fixture",
        "key_prefix": "test",
        "key_digest": secrets.token_bytes(32),
        "created_at": now - timedelta(days=2),
        "expires_at": now + timedelta(days=2),
    }
    return ApiKey(**(values | overrides))


def test_admin_reads_require_authentication(client):
    for path in ("dashboard", "models", "users", "audit-logs", "settings"):
        assert client.get(f"{ADMIN}/{path}").status_code == 401


def test_staff_cannot_read_other_users_or_admin_state(employee_client, admin):
    for path in ("dashboard", "models", "users", f"users/{admin.id}", "audit-logs", "settings"):
        assert employee_client.get(f"{ADMIN}/{path}").status_code == 403


def test_staff_cannot_grant_admin_or_change_settings(employee_client, employee, db):
    assert employee_client.post(USERS, json=_new_user()).status_code == 403
    result = employee_client.patch(
        f"{USERS}/{employee.id}", json={"role": "admin"}, headers=_match(employee.version)
    )
    assert result.status_code == 403
    assert (
        employee_client.patch(SETTINGS, json={"default_rpm": 15}, headers=_match(1)).status_code
        == 403
    )
    db.refresh(employee)
    assert employee.role == "employee"


def test_admin_writes_require_both_csrf_token_and_origin(admin_client, db):
    body = _new_user()
    for headers in (
        {"X-CSRF-Token": ""},
        {"X-CSRF-Token": "invalid"},
        {"Origin": "https://different.invalid"},
    ):
        assert admin_client.post(USERS, json=body, headers=headers).status_code == 403
    assert db.scalar(select(User).where(User.username == body["username"])) is None


def test_dashboard_and_static_model_directory(admin_client):
    assert admin_client.get(f"{ADMIN}/dashboard").status_code == 200
    response = admin_client.get(f"{ADMIN}/models")
    assert response.status_code == 200
    for model_id in MODELS:
        assert model_id in response.text


def test_create_filter_edit_and_audit_user(admin_client, admin, db):
    body = _new_user()
    created = admin_client.post(USERS, json=body)
    assert created.status_code == 201
    user = created.json()
    user_id = UUID(user["id"])
    url = f"{USERS}/{user_id}"
    assert user["role"] == "developer"
    assert user["model_ids"] == body["model_ids"]
    assert user["disabled_at"] is None
    assert db.get(User, user_id).must_change_password
    assert db.get(UserModelPermission, (user_id, "qwen3.8-27b")) is not None
    quota = db.scalars(select(QuotaPolicy).where(QuotaPolicy.user_id == user_id)).one()
    assert (quota.rpm, quota.max_input_bytes) == (12, 4096)
    assert _audit_for(db, created, admin).target_id == str(user_id)

    params = {"q": body["username"], "role": "developer", "status": "active"}
    listed = admin_client.get(USERS, params=params)
    assert [item["id"] for item in listed.json()["items"]] == [str(user_id)]
    for changed in ({"role": "employee"}, {"status": "disabled"}, {"q": "different-username"}):
        assert admin_client.get(USERS, params=params | changed).json()["items"] == []
    duplicate = body | {"username": body["username"].upper()}
    assert admin_client.post(USERS, json=duplicate).status_code == 409

    change = {"role": "employee", "model_ids": [], "quota": {"rpm": 25}}
    assert admin_client.patch(url, json=change).status_code == 428
    headers = _match(user["version"])
    updated = admin_client.patch(url, json=change, headers=headers)
    assert updated.status_code == 200
    assert updated.json()["version"] == user["version"] + 1
    assert admin_client.patch(url, headers=headers, json={"role": "admin"}).status_code == 412
    details = admin_client.get(url)
    assert details.json()["role"] == "employee"
    assert details.json()["model_ids"] == change["model_ids"]
    db.refresh(quota)
    assert quota.rpm == 25
    assert db.get(UserModelPermission, (user_id, "qwen3.8-27b")) is None
    assert db.get(UserModelPermission, (user_id, "qwen3-embedding-4b")) is None

    audit = admin_client.get(f"{ADMIN}/audit-logs")
    assert audit.status_code == 200
    assert str(user_id) in audit.text
    for response in (created, listed, updated, details, audit):
        assert body["temporary_password"] not in response.text
        assert "password_hash" not in response.text
        assert "token_digest" not in response.text


def test_service_accounts_and_unknown_create_fields_are_rejected(admin_client, db):
    body = _new_user()
    # A service identity has no role or password. Deny it even with those fields omitted.
    service = {
        "username": body["username"],
        "display_name": body["display_name"],
        "account_type": "service",
    }
    assert admin_client.post(USERS, json=service).status_code == 422
    for change in (
        {"account_type": "service"},
        {"unexpected": "nonpublic-value"},
        {"quota": {"unexpected": 5}},
        {"quota": {"daily_tokens": 0}},
        {"model_ids": ["not-registered"]},
        {"model_ids": ["qwen3.8-27b", "qwen3.8-27b"]},
    ):
        response = admin_client.post(USERS, json=body | change)
        assert response.status_code == 422
        assert "nonpublic-value" not in response.text
        assert body["temporary_password"] not in response.text
    assert db.scalar(select(User).where(User.username == body["username"])) is None


def test_identity_password_and_status_cannot_be_patched(admin_client, employee):
    url = f"{USERS}/{employee.id}"
    for change in (
        {"account_type": "service"},
        {"username": "renamed"},
        {"temporary_password": secrets.token_urlsafe(24)},
        {"disabled_at": None},
    ):
        response = admin_client.patch(url, headers=_match(employee.version), json=change)
        assert response.status_code == 422
    assert admin_client.get(url).json()["version"] == employee.version


def test_last_admin_cannot_be_disabled_or_demoted(admin_client, admin, db):
    url = f"{USERS}/{admin.id}"
    headers = _match(admin.version)
    assert admin_client.post(f"{url}/disable", headers=headers).status_code == 409
    assert admin_client.patch(url, headers=headers, json={"role": "employee"}).status_code == 409
    db.refresh(admin)
    assert admin.role == "admin" and admin.disabled_at is None
    assert admin_client.get(USERS).status_code == 200


def test_existing_session_rechecks_role(admin_client, employee_client, employee):
    url = f"{USERS}/{employee.id}"
    assert employee_client.get(USERS).status_code == 403
    promoted = admin_client.patch(url, json={"role": "admin"}, headers=_match(employee.version))
    assert promoted.status_code == 200
    assert employee_client.get(USERS).status_code == 200
    revoked = admin_client.patch(
        url, json={"role": "developer"}, headers=_match(promoted.json()["version"])
    )
    assert revoked.status_code == 200
    assert employee_client.get(USERS).status_code == 403


def test_disable_revokes_sessions_and_enable_keeps_keys_frozen(
    admin_client, employee_client, employee, admin, db
):
    now = datetime.now(UTC)
    active = _test_key(employee)
    disabled = _test_key(employee, disabled_at=now)
    deleted = _test_key(employee, deleted_at=now)
    expired = _test_key(employee, expires_at=now - timedelta(days=1))
    keys = [active, disabled, deleted, expired]
    db.add_all(keys)
    db.flush()
    key_version = active.version
    url = f"{USERS}/{employee.id}"
    assert employee_client.get("/api/v1/auth/session").status_code == 200
    stopped = admin_client.post(f"{url}/disable", headers=_match(employee.version))
    assert stopped.status_code == 200
    assert stopped.json()["disabled_at"] is not None
    assert _audit_for(db, stopped, admin).target_id == str(employee.id)
    assert employee_client.get("/api/v1/auth/session").status_code == 401
    db.expire_all()
    assert active.frozen_at is not None and active.version == key_version + 1
    assert disabled.disabled_at == now and deleted.deleted_at == now
    assert all(key.frozen_at is None for key in (disabled, deleted, expired))
    frozen_at = active.frozen_at
    sessions = db.scalars(select(UserSession).where(UserSession.user_id == employee.id)).all()
    assert sessions and all(session.revoked_at is not None for session in sessions)
    enabled = admin_client.post(f"{url}/enable", headers=_match(stopped.json()["version"]))
    assert enabled.status_code == 200 and enabled.json()["disabled_at"] is None
    db.refresh(active)
    assert active.frozen_at == frozen_at
    assert employee_client.get("/api/v1/auth/session").status_code == 401


def test_reset_revokes_sessions_but_preserves_key(admin_client, employee_client, employee, db):
    key = _test_key(employee)
    db.add(key)
    db.flush()
    version = key.version
    token = secrets.token_urlsafe(24)
    response = admin_client.post(
        f"{USERS}/{employee.id}/reset-password",
        headers=_match(employee.version),
        json={"temporary_password": token},
    )
    assert response.status_code == 200
    assert token not in response.text
    assert token not in admin_client.get(f"{ADMIN}/audit-logs").text
    assert employee_client.get("/api/v1/auth/session").status_code == 401
    db.refresh(employee)
    db.refresh(key)
    assert employee.must_change_password
    assert key.version == version
    assert key.disabled_at is key.deleted_at is key.frozen_at is None


def test_settings_are_versioned_validated_and_audited(admin_client, admin, db):
    initial = admin_client.get(SETTINGS).json()
    assert initial["default_key_ttl_days"] == 180
    headers = _match(initial["version"])
    change = {"default_key_ttl_days": 90}
    assert admin_client.patch(SETTINGS, json=change).status_code == 428
    for invalid in (
        {"default_key_ttl_days": None},
        {"default_key_ttl_days": 0},
        {"default_rpm": -1},
        {"global_max_concurrency": False},
        {"upstream_base_url": "unsupported"},
    ):
        assert admin_client.patch(SETTINGS, headers=headers, json=invalid).status_code == 422
    assert admin_client.get(SETTINGS).json()["version"] == initial["version"]
    updated = admin_client.patch(SETTINGS, headers=headers, json=change)
    assert updated.status_code == 200
    assert updated.json()["version"] == initial["version"] + 1
    assert admin_client.patch(SETTINGS, headers=headers, json=change).status_code == 412
    assert admin_client.get(SETTINGS).json()["default_key_ttl_days"] == 90
    event = _audit_for(db, updated, admin)
    assert event.before_data["default_key_ttl_days"] == 180
    assert event.after_data["default_key_ttl_days"] == 90
