from uuid import UUID

from sqlalchemy import select

from app.core.security import digest
from app.db.models import ApiKey, AuditLog, UserModelPermission

MODEL = "qwen3.8-27b"
ME = "/api/v1/me/api-keys"
ADMIN = "/api/v1/admin/api-keys"


def test_once_and_owner(db, admin_client, admin, employee, employee_client):
    db.add(UserModelPermission(user_id=employee.id, model_id=MODEL))
    db.commit()
    data = {"name": "本地", "model_ids": [MODEL]}
    for invalid in [{"user_id": str(admin.id)}, {"expires_at": None}, {"quota": {"rpm": 23}}]:
        assert employee_client.post(ME, json=data | invalid).status_code == 422
    response = employee_client.post(ME, json=data)
    assert response.status_code == 201 and response.headers["cache-control"] == "no-store"
    row = response.json()
    path = ME + "/" + row["id"]
    k = db.get(ApiKey, UUID(row["id"]))
    secret = row.pop("secret")
    assert len(secret) > 42 and k.key_digest == digest(secret) and k.key_prefix == secret[:11]
    assert (k.expires_at - k.created_at).days == 180
    assert admin_client.get(path).status_code == 404
    assert admin_client.delete(path, headers={"If-Match": "1"}).status_code == 404
    for url, client in (
        (path, employee_client),
        (ME, employee_client),
        (ADMIN, admin_client),
        (ADMIN + "/" + row["id"], admin_client),
    ):
        res = client.get(url)
        assert (
            res.status_code == 200
            and secret not in res.text
            and "digest" not in res.text
            and "secret" not in res.text
        )
    assert secret not in repr(vars(k))
    assert all(secret not in repr(vars(a)) for a in db.scalars(select(AuditLog)))
    assert (
        employee_client.post(path + "/disable", headers={"If-Match": "1"}).json()["status"]
        == "disabled"
    )
    assert employee_client.delete(path, headers={"If-Match": "2"}).json()["status"] == "deleted"
    assert (
        admin_client.post(
            ADMIN + "/" + row["id"] + "/unfreeze",
            json={"reason": "测试"},
            headers={"If-Match": "3"},
        ).status_code
        == 409
    )


def test_issue_freeze_thaw(db, employee, admin_client):
    db.add(UserModelPermission(user_id=employee.id, model_id=MODEL))
    db.commit()
    body = {"name": "test", "user_id": str(employee.id), "model_ids": [MODEL], "quota": {"rpm": 7}}
    assert admin_client.post(ADMIN, json=body | {"expires_at": None}).status_code == 422
    assert admin_client.post(ADMIN, json=body | {"model_ids": ["bad"]}).status_code == 422
    row = admin_client.post(ADMIN, json=body).json()
    path = ADMIN + "/" + row["id"]
    assert row["effective_quota"]["rpm"] == 7
    assert (
        admin_client.patch(path, json={"quota": {"rpm": 3}}, headers={"If-Match": "1"}).json()[
            "version"
        ]
        == 2
    )
    user = "/api/v1/admin/users/" + str(employee.id)
    assert admin_client.post(user + "/disable", headers={"If-Match": "1"}).status_code == 200
    kw = {"json": {"reason": "恢复测试"}, "headers": {"If-Match": "3"}}
    assert admin_client.post(path + "/unfreeze", **kw).status_code == 409
    assert admin_client.post(user + "/enable", headers={"If-Match": "2"}).status_code == 200
    assert admin_client.get(path).json()["status"] == "frozen"
    assert admin_client.post(path + "/unfreeze", **kw).json()["status"] == "active"
    assert (
        db.scalar(
            select(AuditLog).where(AuditLog.action == "key.unfreeze", AuditLog.result == "success")
        ).after_data["reason"]
        == "恢复测试"
    )
