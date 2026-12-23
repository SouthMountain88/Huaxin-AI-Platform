from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

from app.gateway.mock import controls

from .support import BODY, CHAT, LLM
from .test_access import login
from .test_budget import wait_for


def test_change_with_live_request(inference):
    client, engine, uid, kid, h = inference
    controls.gate = Event()
    with closing(login(engine)[0]) as admin, ThreadPoolExecutor(1) as pool:
        path = "admin/models/" + LLM

        def change(v):
            version = admin.get(path).json()["version"]
            assert (
                admin.patch(
                    path + "/limits",
                    json={"max_concurrency": v},
                    headers={"If-Match": str(version)},
                ).status_code
                == 200
            )

        req = pool.submit(client.post, CHAT, headers=h, json=BODY)
        try:
            wait_for(lambda: controls.active == 1)
            change(1)
            assert client.post(CHAT, headers=h, json=BODY).status_code == 429
            assert client.get("/internal/concurrency").json()["global"] == 1
        finally:
            controls.gate.set()
            change(None)
        assert req.result().status_code == 200
        assert client.get("/internal/concurrency").json()["global"] == 0
        q = {
            "user_id": str(uid),
            "api_key_id": str(kid),
            "model_id": LLM,
            "channel": "api_key",
            "account_type": "person",
            "group_by": "all",
        }
        data = admin.get("admin/usage", params=q).json()["items"][0]
        assert data["limited_count"] == 1 and data["request_count"] == 1
        assert data["known_tokens"] in admin.get("admin/usage/export", params=q).content.decode(
            "utf8"
        )


def test_three_sources_tie_to_csv_and_daily(inference):
    import csv
    import io

    from sqlalchemy import func, select
    from sqlalchemy.orm import Session

    from app.control.shared import now
    from app.db.models import UsageDaily
    from app.gateway import ledger
    from app.gateway.meter import Meter

    from .test_recovery import pending

    _, engine, uid, kid, _ = inference
    for m in (
        Meter("llm", actual={"total": 23}),
        Meter("llm", estimates={"input": 8, "output": 3}),
        Meter("llm", actual={"input": 6}),
    ):
        rid = pending(engine, uid, kid, now())
        assert ledger.finish(
            engine,
            rid,
            m.values(True)
            | {"status": "succeeded", "status_code": 200, "latency_ms": 5, "finished_at": now()},
        )
    pending(engine, uid, kid, now())
    with closing(login(engine)[0]) as admin:
        q = {
            "user_id": str(uid),
            "api_key_id": str(kid),
            "model_id": LLM,
            "channel": "api_key",
            "account_type": "person",
            "group_by": "all",
        }
        item = admin.get("admin/usage", params=q).json()["items"][0]
        export = admin.get("admin/usage/export", params=q).content.decode("utf-8-sig")
        row = next(csv.DictReader(io.StringIO(export)))
        assert item["request_count"] == 3 and item["input_actual_tokens"] == "6"
        assert item["actual_tokens"] == row["实际 Token"] == "23"
        assert item["estimated_tokens"] == row["估算 Token"] == "11"
        assert item["unknown_count"] == int(row["未知用量笔数"]) == 1
        assert item["reserved_tokens"] == row["在途预留 Token"] == "99"
        with Session(engine) as db:
            assert (
                int(item["known_tokens"])
                == db.scalar(
                    select(func.sum(UsageDaily.total_tokens)).where(UsageDaily.user_id == uid)
                )
                == 34
            )
