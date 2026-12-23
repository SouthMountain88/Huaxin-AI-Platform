from datetime import timedelta

from sqlalchemy import select

from app.control import auth
from app.db.models import UserSession

AUTH = "/api/v1/auth"


def login(client, user, password):
    return client.post(AUTH + "/login", json={"username": user.username, "password": password})


def test_fixed_week(client, employee, password, db, monkeypatch):
    start = auth.now()
    monkeypatch.setattr(auth, "now", lambda: start)
    r = login(client, employee, password)
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert all(x in cookie for x in ["max-age=604800", "httponly", "samesite=strict"])
    row = db.scalar(select(UserSession).filter_by(user_id=employee.id))
    assert row.expires_at == start + timedelta(hours=168)
    monkeypatch.setattr(auth, "now", lambda: start + timedelta(seconds=604799))
    assert client.get(AUTH + "/session").status_code == 200
    monkeypatch.setattr(auth, "now", lambda: start + timedelta(hours=168))
    assert client.get(AUTH + "/session").status_code == 401
