import os
import secrets

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

os.environ["HX_ENV"] = "test"

from app.core.security import hasher
from app.db.models import QuotaPolicy, User
from tests.isolation import isolated


@pytest.fixture
def db(database):
    with database.connect() as conn:
        transaction = conn.begin()
        assert conn.scalar(text("select current_database()")) == "huaxin_v11_test"
        with Session(
            bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False
        ) as session:
            try:
                yield session
            finally:
                session.close()
                transaction.rollback()


@pytest.fixture
def password():
    return secrets.token_urlsafe(20)


def make_user(db, role, password):
    user = User(
        username=f"{role}_{secrets.token_hex(5)}",
        display_name="测试人员",
        role=role,
        account_type="person",
        password_hash=hasher.hash(password),
    )
    db.add(user)
    db.flush()
    db.add(QuotaPolicy(user_id=user.id))
    db.commit()
    return user


@pytest.fixture
def admin(db, password):
    return make_user(db, "admin", password)


@pytest.fixture
def employee(db, password):
    return make_user(db, "employee", password)


@pytest.fixture
def client(db):
    from fastapi.testclient import TestClient

    from app.core.config import get_settings
    from app.core.security import attempts
    from app.db.session import get_db
    from app.main import app

    attempts.entries.clear()
    app.dependency_overrides[get_db] = lambda: db
    origin = get_settings().frontend_origin
    try:
        with TestClient(app, base_url=origin, headers={"Origin": origin}) as c:
            yield c
    finally:
        app.dependency_overrides.clear()


def sign_in(client, user, password):
    response = client.post(
        "/api/v1/auth/login", json={"username": user.username, "password": password}
    )
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return client


def logged_client(client, user, password):
    from fastapi.testclient import TestClient

    from app.core.config import get_settings

    origin = get_settings().frontend_origin
    other = TestClient(client.app, base_url=origin, headers={"Origin": origin})
    try:
        yield sign_in(other, user, password)
    finally:
        other.close()


@pytest.fixture
def admin_client(client, admin, password):
    yield from logged_client(client, admin, password)


@pytest.fixture
def employee_client(client, employee, password):
    yield from logged_client(client, employee, password)


def pytest_configure(config):
    # The Windows sandbox isolates temp folders between processes.
    if os.name == "nt" and not config.option.basetemp:
        config.option.basetemp = str(
            config.rootpath.parent / ".local" / ("pytest-" + secrets.token_hex(8))
        )
        import pathlib

        pathlib.Path(config.option.basetemp).parent.mkdir(exist_ok=True)


@pytest.fixture(scope="session")
def database():
    with isolated() as engine:
        yield engine
