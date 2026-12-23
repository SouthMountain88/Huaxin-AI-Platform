"""Share an employee budget across a real session cookie and a personal API key."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ApiRequestLog, QuotaPolicy, UsageDaily
from app.gateway.mock import controls

from .support import BASE, BODY, CHAT
from .test_access import login
from .test_budget import wait_for


def test_budget_and_reports_span_web_and_key(inference):
    client, engine, *_ = inference
    staff, uid, kid, bearer = login(engine, "employee")
    web = BASE + "/api/v1/playground/chat/completions"
    with closing(staff), closing(login(engine)[0]) as admin, ThreadPoolExecutor(1) as pool:
        with Session(engine) as db, db.begin():
            db.add(QuotaPolicy(user_id=uid, max_concurrency=1, daily_tokens=16))
        controls.gate = Event()
        task = pool.submit(staff.post, web, json=BODY)
        try:
            wait_for(lambda: controls.active == 1)
            blocked = client.post(CHAT, json=BODY, headers=bearer)
            assert blocked.status_code == 429 and blocked.json()["error"]["param"] == "user"
        finally:
            controls.gate.set()
        resp = task.result()
        assert resp.status_code == 200 and "[DONE]" in resp.text
        api = client.post(CHAT, json=BODY, headers=bearer)
        assert api.status_code == 200 and api.json()["usage"]["total_tokens"] == 8
        for denial in [staff.post(web, json=BODY), client.post(CHAT, json=BODY, headers=bearer)]:
            assert denial.status_code == 429 and denial.json()["error"]["code"] == "daily_quota"
        assert client.get("/internal/concurrency").json()["global"] == 0
        with Session(engine) as db:
            rows = db.scalars(
                select(ApiRequestLog).filter_by(user_id=uid, status="succeeded")
            ).all()
            assert len(rows) == 2
            assert {str(r.request_id) for r in rows} == {
                resp.headers["x-request-id"],
                api.headers["x-request-id"],
            }
            daily = db.scalars(select(UsageDaily).filter_by(user_id=uid)).all()
            assert len(daily) == 2 and sum(r.request_count for r in daily) == 2
            for pair in (rows, daily):
                assert {
                    (r.channel, r.api_key_id, r.token_source, r.total_tokens) for r in pair
                } == {("playground", None, "actual", 8), ("api_key", kid, "actual", 8)}
        for report in [
            staff.get("me/usage?group_by=all"),
            admin.get("admin/usage", params={"user_id": str(uid), "group_by": "all"}),
        ]:
            item = report.json()["items"][0]
            assert item["request_count"] == 2 and item["limited_count"] == 3
            assert item["actual_tokens"] == "16"
