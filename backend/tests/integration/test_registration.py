from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.control.registration import Decision, review
from app.control.shared import now
from app.core.security import hasher
from app.db.models import AuditLog, QuotaPolicy, Registration, User, UserModelPermission
from tests.conftest import sign_in

base = "/api/v1"
apply = base + "/auth/register"
login = base + "/auth/login"
queue = base + "/admin/registrations"


def payload(secret, name="lin", number=""):
    return {
        "username": name,
        "display_name": "林宁",
        "employee_no": number,
        "password": secret,
        "confirm_password": secret,
    }


def test_fields(client, password):
    p = payload(password)
    for extra in [
        {"display_name": " "},
        {"role": "admin"},
        {"password": "short", "confirm_password": "short"},
        {"confirm_password": password + "x"},
    ]:
        result = client.post(apply, json=p | extra)
        assert result.status_code == 422 and password not in result.text


def test_identity(client, password):
    for i, num in enumerate(["", None, "z11"]):
        assert client.post(apply, json=payload(password, "user" + str(i), num)).status_code == 201
    assert client.post(apply, json=payload(password, "USER1")).status_code == 409
    assert client.post(apply, json=payload(password, "new", " Z11 ")).status_code == 409


def test_pending(client, password, employee):
    assert client.post(apply, json=payload(password)).is_success
    assert client.post(login, json={"username": "lin", "password": "wrong"}).status_code == 401
    res = client.post(login, json={"username": "lin", "password": password})
    assert (
        res.status_code == 403 and res.json()["code"] == "registration_pending" and not res.cookies
    )
    for path in (queue, base + "/me", base + "/me/api-keys", base + "/me/models"):
        assert client.get(path).status_code == 401
    sign_in(client, employee, password)
    assert client.get(queue).status_code == 403
    assert (
        client.post(
            queue + "/review", json={"ids": [str(uuid4())], "decision": "approved"}
        ).status_code
        == 403
    )


def test_decisions(client, db, password, admin):
    for i in range(2):
        assert (
            client.post(apply, json=payload(password, "u" + str(i), "A" + str(i))).status_code
            == 201
        )
    sign_in(client, admin, password)
    data = client.get(queue, params={"q": "林", "status": "pending"}).json()
    assert data["pending"] == 2 and "password" not in str(data)
    ids = [x["id"] for x in data["items"]]
    for count in [2, 0]:
        r = client.post(queue + "/review", json={"ids": ids + [ids[0]], "decision": "approved"})
        assert r.json() == {"changed": count}
    u = db.scalar(select(User).where(User.username == "u1"))
    assert (u.role, u.display_name, u.employee_no) == ("employee", "林宁", "A1")
    assert db.scalar(select(QuotaPolicy).where(QuotaPolicy.user_id == u.id))
    assert list(
        db.scalars(select(UserModelPermission.model_id).where(UserModelPermission.user_id == u.id))
    ) == ["qwen3.8-27b"]
    assert (
        db.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.action == "registration.approved")
        )
        == 2
    )
    assert client.post(apply, json=payload(password, "foo", "a1")).status_code == 409
    sign_in(client, u, password)
    u.disabled_at = now()
    db.commit()
    assert client.post(apply, json=payload(password, "u1")).status_code == 409
    assert client.post(login, json={"username": "u1", "password": password}).status_code == 401


def test_reapply(client, db, password, admin):
    p = payload(password)
    assert client.post(apply, json=p).status_code == 201
    sign_in(client, admin, password)
    uid = client.get(queue).json()["items"][0]["id"]
    assert client.post(
        queue + "/review", json={"ids": [uid], "decision": "rejected", "reason": "工号有误"}
    ).is_success
    assert (
        client.post(queue + "/review", json={"ids": [uid], "decision": "approved"}).status_code
        == 409
    )
    client.cookies.clear()
    for pwd, code in [(password + "x", 401), (password, 403)]:
        r = client.post(login, json={"username": "lin", "password": pwd})
        assert r.status_code == code and ("工号有误" in r.text) == (code == 403)
    assert client.post(apply, json=payload(password + "x")).status_code == 409
    assert client.post(apply, json=p | {"employee_no": "123"}).status_code == 201
    rows = db.scalars(select(Registration).order_by(Registration.created_at)).all()
    assert len(rows) == 2 and rows[0].reason == "工号有误" and rows[0].password_hash is None
    assert rows[1].status == "pending" and rows[1].password_hash != password


def test_rate(client, password):
    p = payload(password)
    for _ in range(5):
        client.post(apply, json=p)
    assert client.post(apply, json=p).status_code == 429


def test_concurrent_approval(database, password):
    name = uuid4().hex
    with Session(database) as s, s.begin():
        item = Registration(
            username=name, display_name="并发测试", password_hash=hasher.hash(password)
        )
        actor = User(username=uuid4().hex, display_name="管理员", role="admin")
        s.add_all([item, actor])
        s.flush()
        uid, aid = item.id, actor.id

    def process(_):
        with Session(database) as s:
            return review(
                Decision(ids=[uid], decision="approved"),
                SimpleNamespace(state=SimpleNamespace(request_id=uuid4())),
                s,
                s.get(User, aid),
            )["changed"]

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(process, range(2))) == [0, 1]
    with Session(database) as s:
        assert s.scalar(select(func.count()).select_from(User).where(User.username == name)) == 1
