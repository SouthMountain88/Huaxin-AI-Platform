import secrets
from datetime import timedelta

from sqlalchemy import select, update

from app.control.auth import COOKIE
from app.control.shared import now
from app.core.security import digest
from app.db.models import AuditLog, UserSession

AUTH = "/api/v1/auth"


def login(client, user, password):
    return client.post(
        AUTH + "/login", json={"username": user.username.upper(), "password": password}
    )


def test_cookie_session_logout(client, employee, password, db):
    r = login(client, employee, password)
    assert r.status_code == 200 and r.json()["user"]["role"] == "employee"
    assert "httponly" in r.headers["set-cookie"].lower()
    token = client.cookies[COOKIE]
    row = db.scalar(select(UserSession).where(UserSession.user_id == employee.id))
    assert row.token_digest == digest(token) and row.csrf_digest == digest(r.json()["csrf_token"])
    assert client.get(AUTH + "/session").json()["csrf_token"] == r.json()["csrf_token"]
    assert client.post(AUTH + "/logout").status_code == 403
    r = client.post(AUTH + "/logout", headers={"X-CSRF-Token": r.json()["csrf_token"]})
    assert r.status_code == 204
    assert client.get("/api/v1/me").status_code == 401
    client.cookies.set(COOKIE, token)
    assert client.get(AUTH + "/session").status_code == 401
    db.expire_all()
    assert db.get(UserSession, row.id).revoked_at


def test_first_login(client, employee, password, db):
    employee.must_change_password = True
    db.commit()
    result = login(client, employee, password)
    assert result.json()["user"]["must_change_password"]
    assert client.get("/api/v1/me").status_code == 403
    client.headers["X-CSRF-Token"] = result.json()["csrf_token"]
    new = secrets.token_urlsafe(16)
    assert (
        client.post(
            "/api/v1/me/password", json={"old_password": "wrong", "new_password": new}
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/v1/me/password", json={"old_password": password, "new_password": new}
        ).status_code
        == 204
    )
    assert client.get(AUTH + "/session").status_code == 401
    assert login(client, employee, password).status_code == 401
    assert not login(client, employee, new).json()["user"]["must_change_password"]


def test_expiry(client, employee, password, db):
    for column in ["expires_at", "last_seen_at"]:
        assert login(client, employee, password).status_code == 200
        at = now() - timedelta(hours=2)
        db.execute(
            update(UserSession)
            .where(UserSession.token_digest == digest(client.cookies[COOKIE]))
            .values(
                created_at=at - timedelta(minutes=1),
                last_seen_at=at,
                expires_at=now() - timedelta(minutes=1)
                if column == "expires_at"
                else now() + timedelta(hours=1),
            )
        )
        db.commit()
        assert client.get(AUTH + "/session").status_code == 401


def test_disabled_and_redaction(client, employee, password, db):
    assert login(client, employee, password).status_code == 200
    employee.disabled_at = now()
    db.commit()
    assert client.get(AUTH + "/session").status_code == 401
    assert login(client, employee, password).status_code == 401
    r = client.post(
        AUTH + "/login",
        json={"username": employee.username, "password": password, "extra": password},
    )
    assert r.status_code == 422 and password not in r.text
    entries = db.scalars(select(AuditLog).where(AuditLog.actor_id == employee.id)).all()
    assert {e.result for e in entries} == {"success", "failure"}
    assert all(password not in repr(vars(e)) for e in entries)


def test_origin_and_login_limit(client, admin, password):
    payload = {"username": admin.username, "password": password}
    assert (
        client.post(
            AUTH + "/login", json=payload, headers={"origin": "https://example.invalid"}
        ).status_code
        == 403
    )
    for _ in range(8):
        assert login(client, admin, "wrong").status_code == 401
    assert login(client, admin, password).status_code == 429
