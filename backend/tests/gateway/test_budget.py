import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import ApiRequestLog as Log
from app.db.models import Model, QuotaPolicy, SystemSettings, UsageDaily
from app.gateway.mock import controls

from .support import BODY, CHAT, LLM, add_key, seed


def wait_for(fn):
    until = time.monotonic() + 12
    while not fn():
        if time.monotonic() > until:
            raise AssertionError("timeout waiting for expected state")
        time.sleep(0.015)


def test_concurrent_waves(inference):
    c, engine, *_ = inference
    people = [seed(engine) for _ in range(50)]
    uids = [item[0] for item in people]
    for n in (1, 10, 30, 50):
        controls.peak = 0
        controls.gate = Event()
        limit = min(n, 30)
        with ThreadPoolExecutor(n) as pool:
            futures = [pool.submit(c.post, CHAT, json=BODY, headers=p[2]) for p in people[:n]]
            try:
                wait_for(
                    lambda limit=limit, futures=futures, n=n: (
                        controls.active == limit and sum(f.done() for f in futures) == n - limit
                    )
                )
                assert controls.peak == limit
                assert c.get("/internal/concurrency").json()["global"] == limit
                wait_for(lambda: engine.pool.checkedout() == 1)
            finally:
                controls.gate.set()
            codes = [f.result().status_code for f in futures]
            assert codes.count(200) == limit and codes.count(429) == n - limit
            assert c.get("/internal/concurrency").json()["global"] == 0
            print(
                "wave",
                n,
                "peak",
                controls.peak,
                "ok",
                codes.count(200),
                "rejected",
                codes.count(429),
            )
    with Session(engine) as db:
        counts = dict(
            db.execute(
                select(Log.status, func.count()).where(Log.user_id.in_(uids)).group_by(Log.status)
            ).all()
        )
        assert counts == {"rejected": 20, "succeeded": 71}
        assert (
            db.scalar(
                select(func.sum(UsageDaily.request_count)).where(UsageDaily.user_id.in_(uids))
            )
            == 71
        )


def test_distinct_scopes_and_service(inference):
    c, engine, uid, kid, h = inference
    _, _, svc, _ = seed(engine, None)
    _, _, svc2, _ = seed(engine, None)
    with Session(engine) as db, db.begin():
        _, other = add_key(db, uid, [LLM])
        db.add(QuotaPolicy(api_key_id=kid, max_concurrency=1))
        db.get(SystemSettings, 1).service_max_concurrency = 1
        db.get(Model, LLM).max_concurrency = 3
    controls.gate = Event()
    with ThreadPoolExecutor(3) as pool:
        try:

            def request(auth):
                return c.post(CHAT, json=BODY, headers=auth)

            a = pool.submit(request, h)
            wait_for(lambda: controls.active == 1)
            assert request(h).status_code == 429
            b = pool.submit(request, other)
            wait_for(lambda: controls.active == 2)
            assert request(other).status_code == 429
            s = pool.submit(request, svc)
            wait_for(lambda: controls.active == 3)
            assert request(svc2).status_code == 429
            assert request(seed(engine)[2]).status_code == 429
            assert c.get("/internal/concurrency").json()["account_type"] == {
                "person": 2,
                "service": 1,
            }
        finally:
            controls.gate.set()
            with Session(engine) as db, db.begin():
                db.get(Model, LLM).max_concurrency = None
                db.get(SystemSettings, 1).service_max_concurrency = 10
        assert all(f.result().status_code == 200 for f in (a, b, s))
    assert c.get("/internal/concurrency").json()["global"] == 0


def test_rpm_shared(inference):
    c, engine, uid, kid, h = inference
    with Session(engine) as db, db.begin():
        _, other = add_key(db, uid, [LLM])
        db.add_all([QuotaPolicy(user_id=uid, rpm=2), QuotaPolicy(api_key_id=kid, rpm=1)])
    assert c.post(CHAT, json=BODY, headers=h).status_code == 200
    rejected = c.post(CHAT, json=BODY, headers=h)
    assert rejected.status_code == 429 and int(rejected.headers["Retry-After"]) > 0
    assert c.post(CHAT, json=BODY, headers=other).status_code == 200
    assert c.post(CHAT, json=BODY, headers=other).status_code == 429


def test_inflight_across_keys(inference):
    c, engine, uid, kid, h = inference
    with Session(engine) as db, db.begin():
        _, other = add_key(db, uid, [LLM])
        db.add_all(
            [
                QuotaPolicy(user_id=uid, daily_tokens=20, monthly_tokens=25),
                QuotaPolicy(api_key_id=kid, daily_tokens=7),
            ]
        )
    controls.gate = Event()
    with ThreadPoolExecutor(2) as pool:
        futures = [
            pool.submit(c.post, CHAT, json=BODY | {"max_tokens": 26}, headers=auth)
            for auth in (h, other)
        ]
        try:
            wait_for(lambda: any(f.done() for f in futures))
            r = next(f.result() for f in futures if f.done())
            assert r.status_code == 429 and r.json()["error"]["code"] == "daily_quota"
            with Session(engine) as db:
                assert (
                    db.scalar(
                        select(Log.reserved_tokens).where(
                            Log.user_id == uid, Log.status == "in_progress"
                        )
                    )
                    == 30
                )
        finally:
            controls.gate.set()
        assert sorted(f.result().status_code for f in futures) == [200, 429]
    if futures[0].result().status_code == 429:
        assert c.post(CHAT, json=BODY, headers=h).status_code == 200
    assert c.post(CHAT, json=BODY, headers=h).status_code == 429
    assert c.post(CHAT, json=BODY, headers=other).status_code == 200
