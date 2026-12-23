"""Trace each operation by its server-generated request ID, including failed writes."""

import secrets
from uuid import UUID

from sqlalchemy import event, select
from sqlalchemy.exc import SQLAlchemyError

from app.control.auth import COOKIE
from app.db.models import AuditLog, UserModelPermission

AUTH = "/api/v1/auth"
USERS = "/api/v1/admin/users"
AUDIT = "/api/v1/admin/audit-logs"


def _events(db, response):
    request_id = UUID(response.headers["X-Request-ID"])
    return db.scalars(
        select(AuditLog).where(AuditLog.request_id == request_id).order_by(AuditLog.id)
    ).all()


def _assert_rejected_edit(db, response, actor, target_id, error):
    (row,) = _events(db, response)
    assert row.action == "user.update"
    assert row.actor_id == actor.id
    assert row.target_type == "user" and row.target_id == str(target_id)
    assert row.result == "failure" and row.error_type == error
    assert row.before_data is None and row.after_data is None


def test_auth_events_are_traceable_without_credentials(
    client, admin_client, employee, password, db
):
    invalid = secrets.token_urlsafe(24)
    rejected = client.post(
        f"{AUTH}/login", json={"username": employee.username, "password": invalid}
    )
    assert rejected.status_code == 401
    login = client.post(f"{AUTH}/login", json={"username": employee.username, "password": password})
    assert login.status_code == 200
    cookie = client.cookies[COOKIE]
    csrf = login.json()["csrf_token"]
    logout = client.post(f"{AUTH}/logout", headers={"X-CSRF-Token": csrf})
    assert logout.status_code == 204

    for response, action, result, error in (
        (rejected, "login", "failure", "invalid_credentials"),
        (login, "login", "success", None),
        (logout, "logout", "success", None),
    ):
        (row,) = _events(db, response)
        assert row.actor_id == employee.id and row.target_id == str(employee.id)
        assert (row.action, row.result, row.error_type) == (action, result, error)
        assert row.before_data is None and row.after_data is None

    response = admin_client.get(AUDIT, params={"actor_id": str(employee.id)})
    assert response.status_code == 200
    assert {item["request_id"] for item in response.json()["items"]} == {
        r.headers["X-Request-ID"] for r in (rejected, login, logout)
    }
    for value in (invalid, password, cookie, csrf, employee.password_hash):
        assert value not in response.text


def test_role_and_grant_changes_have_distinct_diffs_and_one_request(
    admin_client, admin, employee, db
):
    models = ["qwen3.8-27b", "qwen3-embedding-4b"]
    version = employee.version
    user_id = str(employee.id)
    response = admin_client.patch(
        f"{USERS}/{user_id}",
        json={"role": "developer", "model_ids": models},
        headers={"If-Match": str(version)},
    )
    assert response.status_code == 200
    rows = _events(db, response)
    assert len(rows) == 3
    assert all(r.actor_id == admin.id and r.target_id == user_id for r in rows)
    assert all(r.result == "success" and r.error_type is None for r in rows)
    events = {row.action: row for row in rows}
    role = events["user.role"]
    assert role.before_data == {"role": "employee"}
    assert role.after_data == {"role": "developer"}
    grants = events["user.permissions"]
    assert grants.before_data == {"model_ids": []}
    assert grants.after_data == {"model_ids": sorted(models)}
    update = events["user.update"]
    assert update.before_data["version"] == version
    assert update.after_data["version"] == version + 1

    # All three rows share the same request and can share a timestamp. Pagination
    # must still produce each individual audit row exactly once.
    filters = {"actor_id": str(admin.id), "target_id": user_id, "result": "success"}
    pages = [
        admin_client.get(AUDIT, params=filters | {"page": page, "page_size": 2}).json()
        for page in (1, 2)
    ]
    assert all(page["total"] == 3 for page in pages)
    assert [item["id"] for page in pages for item in page["items"]] == [
        row.id for row in reversed(rows)
    ]
    filtered = admin_client.get(AUDIT, params=filters | {"action": "user.permissions"}).json()
    assert filtered["total"] == 1
    item = filtered["items"][0]
    assert item["actor_name"] == admin.display_name
    assert item["before_data"] == grants.before_data
    assert item["after_data"] == grants.after_data


def test_rejected_writes_record_real_actor_and_reason(
    admin_client, employee_client, admin, employee, db
):
    user_id, version = employee.id, employee.version
    url = f"{USERS}/{user_id}"
    stale = admin_client.patch(url, json={"role": "admin"}, headers={"If-Match": str(version + 1)})
    assert stale.status_code == 412
    _assert_rejected_edit(db, stale, admin, user_id, "version_conflict")
    denied = employee_client.patch(url, json={"role": "admin"}, headers={"If-Match": str(version)})
    assert denied.status_code == 403
    _assert_rejected_edit(db, denied, employee, user_id, "forbidden")
    db.refresh(employee)
    assert (employee.role, employee.version) == ("employee", version)
    result = admin_client.get(
        AUDIT, params={"result": "failure", "action": "user.update", "target_id": str(user_id)}
    ).json()
    assert {row["error_type"] for row in result["items"]} == {"forbidden", "version_conflict"}


def test_invalid_grant_rolls_back_staged_role_change_and_success_audit(
    admin_client, admin, employee, db
):
    user_id, version = employee.id, employee.version
    response = admin_client.patch(
        f"{USERS}/{user_id}",
        json={"role": "developer", "model_ids": ["unregistered"]},
        headers={"If-Match": str(version)},
    )
    assert response.status_code == 422
    _assert_rejected_edit(db, response, admin, user_id, "invalid_field")
    db.refresh(employee)
    assert employee.role == "employee" and employee.version == version


def test_final_audit_insert_failure_rolls_back_changes_and_prior_events(
    admin_client, admin, employee, db
):
    user_id, version = employee.id, employee.version

    def fail_final_insert(mapper, connection, row):
        # The user and grants have been flushed at this point. Keep the separate
        # rejection transaction operational so we can check its sanitized event.
        if (
            row.target_id == str(user_id)
            and row.action == "user.update"
            and row.result == "success"
        ):
            raise SQLAlchemyError("private failure detail")

    event.listen(AuditLog, "before_insert", fail_final_insert)
    try:
        response = admin_client.patch(
            f"{USERS}/{user_id}",
            json={"role": "developer", "model_ids": ["qwen3.8-27b"]},
            headers={"If-Match": str(version)},
        )
    finally:
        event.remove(AuditLog, "before_insert", fail_final_insert)

    assert response.status_code == 503
    assert "private failure detail" not in response.text
    _assert_rejected_edit(db, response, admin, user_id, "SQLAlchemyError")
    db.refresh(employee)
    assert employee.role == "employee" and employee.version == version
    assert (
        db.scalar(select(UserModelPermission).where(UserModelPermission.user_id == user_id)) is None
    )
