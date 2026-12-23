"""Test fresh deployment settings in an isolated control-app session."""

import json
from pathlib import Path


def test_fresh_policy(admin_client, employee_client, employee):
    profile = Path(__file__).resolve().parents[3] / "deploy/final-defaults.json"
    patch = json.loads(profile.read_text())["fresh_database_only"]
    path = "/api/v1/admin/settings"
    account = f"/api/v1/admin/users/{employee.id}"
    settings = admin_client.get(path).json()
    assert settings["default_max_output_tokens"] == 4096
    headers = {"If-Match": str(settings["version"])}

    def cap():
        return employee_client.get("/api/v1/me/models").json()["quota"]["max_output_tokens"]

    assert cap() == 4096
    response = admin_client.patch(path, json=patch, headers=headers)
    assert response.status_code == 200 and cap() == 16384
    assert admin_client.patch(path, json=patch, headers=headers).status_code == 412
    assert (
        admin_client.patch(
            account,
            json={"quota": {"max_output_tokens": 768}},
            headers={"If-Match": str(employee.version)},
        ).status_code
        == 200
    )
    for limit in (4096, 16384):
        headers = {"If-Match": str(admin_client.get(path).json()["version"])}
        assert (
            admin_client.patch(
                path, json={"default_max_output_tokens": limit}, headers=headers
            ).status_code
            == 200
        )
        assert cap() == 768
