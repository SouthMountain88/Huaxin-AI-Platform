import asyncio
import json
import os
import socket
import sys
import threading
import time
import traceback
from contextlib import ExitStack
from pathlib import Path

import httpx
from p1cases import SITE, Driver
from p1gate import Gate, Halt, ensure
from sqlalchemy import text

from phase5 import linux_lab as lab

root = Path.cwd()
offline = os.environ.get("P1_MODE") == "offline"
lock = threading.Lock()


def emit(obj):
    with lock:
        print(json.dumps(obj, default=str), flush=True)


def adapt():
    original = lab.configure
    provision = lab.provision

    def config(*args):
        cfg = original(*args)
        llm = cfg.catalogue.models[0]
        llm.native_vision = True
        llm.image_count = 5
        llm.max_body_bytes = 1179648 * 5
        return cfg

    def identities(engine, catalogue):
        from secrets import token_urlsafe

        from sqlalchemy.orm import Session

        from app.core.security import hasher
        from app.db.models import User, UserModelPermission

        keys, accounts = provision(engine, catalogue)
        with Session(engine) as db, db.begin():
            db.execute(text("update system_settings set service_max_concurrency=4 where id=1"))
            from datetime import UTC, datetime, timedelta

            from app.core.security import digest
            from app.db.models import ApiKey, ApiKeyPermission

            for i in range(4):
                u = User(
                    username=f"p1svc{i}",
                    role=None,
                    display_name=f"svc{i}",
                    account_type="service",
                )
                db.add(u)
                db.flush()
                raw = "hx_" + token_urlsafe(32)
                key = ApiKey(
                    user_id=u.id,
                    key_prefix=raw[:11],
                    key_digest=digest(raw),
                    name="p1",
                    expires_at=datetime.now(UTC) + timedelta(hours=4),
                )
                db.add(key)
                db.flush()
                for m in catalogue.models:
                    db.add(UserModelPermission(user_id=u.id, model_id=m.model_id))
                    db.add(ApiKeyPermission(api_key_id=key.id, model_id=m.model_id))
                keys.append(raw)
            for i in range(5, 12):
                name = "web_extra" + str(i)
                pwd = token_urlsafe(24)
                u = User(
                    username=name,
                    role="employee",
                    display_name=name,
                    password_hash=hasher.hash(pwd),
                )
                db.add(u)
                db.flush()
                db.add(UserModelPermission(user_id=u.id, model_id=catalogue.models[0].model_id))
                accounts.append((name, pwd))
        return keys, accounts

    lab.configure = config
    lab.provision = identities


def bills(engine):
    with engine.connect() as c:
        logs = [
            dict(r)
            for r in c.execute(
                text(
                    "select request_id::text rid,model_id,status,reserved_tokens,token_source,input_tokens,output_tokens,total_tokens,ttft_ms,latency_ms,error_type,vector_count,scored_document_count from api_request_logs order by created_at"
                )
            ).mappings()
        ]
        daily = list(
            c.execute(
                text(
                    "select coalesce(sum(request_count),0)::bigint,coalesce(sum(total_tokens),0)::bigint from usage_daily"
                )
            ).one()
        )
        bad = c.scalar(
            text("""with a as (select user_id,api_key_id,model_id,channel,token_source,(created_at at time zone 'Asia/Shanghai')::date usage_date,count(*) n,sum(total_tokens) t from api_request_logs where status not in ('rejected','in_progress') group by 1,2,3,4,5,6),
        b as (select user_id,api_key_id,model_id,channel,token_source,usage_date,request_count,total_tokens from usage_daily)
        select count(*) from ((table a except table b) union all (table b except table a)) d""")
        )
        return logs, daily, bad


def reconcile(driver, engine, old, totals):
    rows, daily, bad = bills(engine)
    new = [r for r in rows if r["rid"] not in old]
    g = driver.g
    emit({"event": "database", "batch": g.batch, "rows": new, "daily": daily, "differences": bad})
    ensure(
        not bad
        and len(rows) == len({x["rid"] for x in rows})
        and all(
            x["reserved_tokens"] is None
            and x["status"] == "succeeded"
            and x["token_source"] == "actual"
            for x in rows
        ),
        "db reconciliation",
    )
    ensure(daily == [len(rows), sum(x["total_tokens"] for x in rows)], "daily")
    if g.row["path"] == "direct":
        ensure(
            not new and all(x["ip"] == driver.direct_ip for x in driver.records),
            "direct",
        )
    elif g.batch == 1:
        ensure(totals == [x["total_tokens"] for x in new], "sdk usage")
    else:
        ensure(
            len(new) == len(totals)
            and {r["rid"]: r["total_tokens"] for r in new}
            == {r["rid"]: r["tokens"] for r in driver.records},
            "request usage",
        )
    return {r["rid"] for r in rows}


def fixture(stack):
    ensure(
        [n for _, n in socket.if_nameindex()] == ["lo"] and Path("/.dockerenv").exists(),
        "network",
    )
    from app.gateway import meter, mock
    from scripts import rc2_rehearsal

    def tokens(s):
        if isinstance(s, list):
            return sum(180 if x["type"] == "image_url" else tokens(x["text"]) for x in s)
        return len(s) if len(s) > 1000 else len(s.encode())

    meter.tokens = mock.tokens = tokens
    rc2_rehearsal.fake_models(stack)


def fake():
    return {
        "sample_time": time.time(),
        "healthy": True,
        "authorized": True,
        "idle_window": True,
        "gpu3_idle": True,
        "temperatures": [35] * 4,
        "kv_peak": 0,
        "preemptions_delta": 0,
        "waiting_growth_seconds": 0,
        "idle": True,
    }


async def perform(d, watch):
    t = asyncio.create_task(d.batch())
    try:
        while not t.done():
            d.g.guard()
            if d.g.drain_until and time.monotonic() >= d.g.drain_until:
                raise Halt("drain timeout")
            await asyncio.wait([t], timeout=0.2)
        return t.result()
    finally:
        if not t.done():
            d.g.halted = True
            d.emit({"event": "forced_cancel", "batch": d.g.batch, "utc": time.time()})
            t.cancel()
        await asyncio.gather(t, return_exceptions=True)


def main():
    ensure(sys.platform == "linux" and os.geteuid() != 0, "isolation")
    os.environ["HX_ENV"] = "phase5_real"
    adapt()
    with ExitStack() as stack:
        if offline:
            fixture(stack)
        else:
            from p1watch import Attended

            live = Attended(root, emit)
        g = Gate(
            root,
            lambda: fake() if offline else live.snapshot(),
            emit,
            time.monotonic() if offline else live.start,
        )
        from p1trace import install

        install(stack, g, emit, offline)
        old = set()
        try:
            with lab.environment(root, g) as (engine, keys, accounts):
                d = Driver(g, keys, accounts, emit, offline)
                if not offline:
                    live.start_monitor(engine, g)
                else:
                    import p1watch
                    from p1watch import Live

                    def synthetic_sample(m, c):
                        m.latest = fake() | {"queues": [[0, 0]] * 3}
                        cards = []
                        with (root / "resources.jsonl").open("a") as file:
                            file.write(json.dumps(m.latest | {"host": {}, "cards": cards}) + "\n")

                    import phase5.rc2_watch

                    phase5.rc2_watch.Monitor.sample = synthetic_sample
                    p1watch.services = lambda: "synthetic"
                    m = Live(root, engine, lambda: True)
                    m.g = g
                    m.emit = emit
                    m.before = "synthetic"
                    m.offset = 0
                    m.thread.start()
                    stack.callback(m.done.set)

                try:
                    with httpx.Client(trust_env=False, timeout=3) as c:
                        ensure(
                            c.get(SITE + "/workspace/chat").headers.get("x-test-revision")
                            == "P5-FINAL-RC2",
                            "proxy",
                        )
                        for p in (18580, 18582):
                            c.get(f"http://127.0.0.1:{p}/internal/ready").raise_for_status()
                    for n in range(1, 9 if offline else len(g.rows) + 1):
                        confirmation = f"GO {n}" if offline else live.confirm(n, g.rows[n - 1])
                        g.begin(n, confirmation)
                        totals = asyncio.run(perform(d, g.watch))
                        if not offline:
                            live.drain()
                        if offline:
                            ensure(not m.bad.is_set(), "offline monitor")
                        old = reconcile(d, engine, old, totals)
                        g.close(True, sum(totals))
                finally:
                    g.paused = True
                    if not offline:
                        live.finish()
                    else:
                        m.done.set()
                        m.thread.join(8)
                        ensure(not m.thread.is_alive() and not m.bad.is_set(), "monitor teardown")
                        with httpx.Client(timeout=2, trust_env=False) as client:
                            gw = (
                                client.get("http://127.0.0.1:18580/internal/concurrency")
                                .raise_for_status()
                                .json()["global"]
                            )
                        emit({"event": "offline_idle", "gateway": gw})
                        ensure(gw == 0, "not drained")
                    logs, daily, bad = bills(engine)
                    emit(
                        {
                            "event": "audit",
                            "busy": sum(x["status"] == "rejected" for x in logs),
                            "pending": sum(
                                x["status"] == "in_progress" or x["reserved_tokens"] is not None
                                for x in logs
                            ),
                            "differences": bad,
                        }
                    )
                    emit({"event": "final_db", "rows": logs, "daily": daily, "differences": bad})
        finally:
            emit(
                {
                    "event": "end",
                    "inference": g.inference,
                    "probes": g.probes,
                    "reserved": g.reserved,
                    "spent": g.spent,
                    "batch": g.batch,
                }
            )


if __name__ == "__main__":
    try:
        main()
    except BaseException as exc:  # noqa: BLE001 - fail closed on any transport, guard or monitor fault
        while isinstance(exc, BaseExceptionGroup):
            exc = exc.exceptions[0]
        emit(
            {
                "event": "halt",
                "reason": str(exc) if isinstance(exc, Halt) else type(exc).__name__,
                "trace": [
                    (Path(f.filename).name, f.lineno)
                    for f in traceback.extract_tb(exc.__traceback__)[-7:]
                ],
            }
        )
        if offline:
            traceback.print_exception(exc)
        sys.exit(1)
