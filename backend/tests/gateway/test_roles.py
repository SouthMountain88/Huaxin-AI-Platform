from contextlib import closing

import pytest

from .support import BASE, BODY, CHAT, EMBED, LLM, RERANK, SORT, VEC, seed
from .test_access import login


@pytest.mark.parametrize(("path", "body"), [(VEC, EMBED), (SORT, RERANK)])
def test_legacy_and_role_boundary(inference, path, body):
    c, engine, *_ = inference
    staff, uid, _, old = login(engine, "employee")  # Deliberate legacy three-model grants.
    admin, _, _, admin_key = login(engine)
    _, _, service, _ = seed(engine, None)
    mid = body["model"]
    url = f"admin/users/{uid}"

    def change(**patch):
        v = admin.get(url).json()["version"]
        return admin.patch(url, headers={"If-Match": str(v)}, json=patch)

    def docs():
        return {
            m["model_id"]
            for m in staff.get("me/models?include_examples=true").json()["documentation"]
        }

    issue = {"name": "restricted", "model_ids": [mid]}
    with closing(staff), closing(admin):
        assert docs() == {LLM}
        assert [m["id"] for m in c.get("/v1/models", headers=old).json()["data"]] == [LLM]
        assert change(model_ids=[mid]).status_code == 422
        assert (
            admin.post(
                "admin/users",
                json={
                    "role": "employee",
                    "username": "deny4",
                    "display_name": "test",
                    "model_ids": [mid],
                },
            ).status_code
            == 422
        )
        assert staff.post("me/api-keys", json=issue).status_code == 422
        assert c.post(path, json=body, headers=old).status_code == 403
        assert change(role="developer").json()["model_ids"] == [LLM]
        assert c.post(path, json=body, headers=old).status_code == 403
        assert change(model_ids=[LLM, mid]).status_code == 200
        assert docs() == {LLM, mid}
        assert staff.post(BASE + "/api/v1/playground" + path[3:], json=body).status_code == 403
        issued = staff.post("me/api-keys", json=issue)
        assert issued.status_code == 201
        personal = {"Authorization": "Bearer " + issued.json()["secret"]}
        assert c.post(CHAT, json=BODY, headers=personal).status_code == 403
        for key in (personal, old, admin_key, service):
            assert c.post(path, json=body, headers=key).status_code == 200
        assert change(role="employee").json()["model_ids"] == [LLM]
        assert c.post(path, json=body, headers=personal).status_code == 403
        assert docs() == {LLM}
        assert c.post(path, json=body, headers=old).status_code == 403
        assert c.post(CHAT, json=BODY, headers=old).status_code == 200
        assert change(role="developer").json()["model_ids"] == [LLM]
        assert c.post(path, json=body, headers=old).status_code == 403


def test_admin_documentation_does_not_authorize_calls(inference):
    c, engine, *_ = inference
    admin, uid, _, key = login(engine)
    with closing(admin):
        url = f"admin/users/{uid}"
        version = admin.get(url).json()["version"]
        result = admin.patch(url, json={"model_ids": []}, headers={"If-Match": str(version)})
        assert result.status_code == 200
        directory = admin.get("me/models?include_examples=true").json()
        assert len(directory["documentation"]) == 3 and directory["items"] == []
        assert admin.get("admin/models").status_code == 200
        assert c.post(CHAT, json=BODY, headers=key).status_code == 403
        assert (
            admin.post(BASE + "/api/v1/playground/chat/completions", json=BODY).status_code == 403
        )
