import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import retention
from app.control import monitoring
from app.control.shared import now
from app.db.models import AuditLog, GpuMetric, HostMetric, User
from app.monitor import hardware, history, service
from tests.isolation import isolated


def test_four_cards_missing_and_weighted_history():
    t = now().replace(second=0, microsecond=0)
    a = t.replace(minute=0) - timedelta(hours=1)
    host, cards = hardware.simulated(0)
    c = service.Collector("mock", None, "/")
    cards[0]["power_w"] = None
    cards[1]["processes"] = None
    c.capture(a, host, cards + [cards[2]], 4, {})
    assert len(c.snapshot["cards"]) == 4 and cards[3]["processes"] == []
    assert c.snapshot["status"] == "partial"
    first = cards[0] | {"power_w": 10}
    c.capture(a + timedelta(seconds=5), host, [first], 4, {})
    c.capture(a + timedelta(minutes=1), host, [first | {"power_w": 40}], 4, {})
    c.capture(a + timedelta(minutes=1, seconds=5), host, [first | {"power_w": 70}], 4, {})
    assert c.snapshot["cards"][1]["stale"]
    with isolated() as e, Session(e) as s:
        history.commit(e, c.pending)
        history.commit(e, c.pending)
        assert s.scalar(select(func.count()).select_from(GpuMetric)) == 5
        assert s.scalar(select(func.count()).select_from(HostMetric)) == 2
        for r in ("24h", "7d", "30d"):
            point = history.history(s, t, r, "mock", 0)["points"][0]
            assert (
                point["power_w_avg"] == 40
                and point["power_w_samples"] == 3
                and point["power_w_peak"] == 70
            )
        assert not history.history(s, t, "24h", "local")["points"]
    assert service.Collector("mock", None, "/").snapshot["at"] is None


def test_nvml_and_status(monkeypatch):
    def fail(*args):
        raise RuntimeError

    assert hardware.devices(
        SimpleNamespace(
            nvmlInit=lambda: None, nvmlDeviceGetCount=lambda: 0, nvmlShutdown=lambda: None
        )
    ) == ([], 0)
    assert hardware.safe(lambda: hardware.devices(SimpleNamespace(nvmlInit=fail))) is None
    n = SimpleNamespace(
        nvmlDeviceGetHandleByIndex=lambda i: i,
        nvmlDeviceGetUUID=lambda i: "fake",
        nvmlDeviceGetComputeRunningProcesses=fail,
    )
    row = hardware.gpu(n, 0)
    assert row["processes"] is row["controller_pct"] is row["power_w"] is None
    monkeypatch.setattr(monitoring, "fetch", lambda _: None)
    assert monitoring.live()["status"] == "unavailable"
    monkeypatch.setattr(
        monitoring,
        "fetch",
        lambda k: {
            "mode": monitoring.get_settings().monitor_mode,
            "at": (now() - timedelta(minutes=2)).isoformat(),
            "health": {},
            "interval": 5,
        },
    )
    assert monitoring.live()["status"] == "stale"
    assert hardware.host(".")["logical"] > 0


def test_recovery_and_timeout(monkeypatch):
    async def checked(mode):
        return {}

    monkeypatch.setattr(service, "health", checked)

    async def demo():
        import time

        c = service.Collector("mock", None, "/")
        c.interval = 0.02
        assert await c.bounded("missing", lambda: time.sleep(0.2) or True) is None
        c.interval = 5
        c.capture(now() - timedelta(minutes=2), *hardware.simulated(1), 4, {})
        await c.tick()
        assert c.snapshot["persist"] == "failed" and len(c.pending) >= 10
        with isolated() as e:
            c.engine = e
            await c.tick()
            assert c.snapshot["persist"] == "ok"
            from app.db.models import SystemSettings

            with Session(e) as s, s.begin():
                policy = s.get(SystemSettings, 1)
                policy.gpu_sample_interval_seconds = 15
                policy.version += 1
                version = policy.version
            await c.tick()
            assert c.interval == 15 and c.snapshot["version"] == version
        c.executor.shutdown()

    asyncio.run(demo())


def test_cleanup_bounds_preview_resume_audit():
    t = now().replace(second=0, microsecond=0)
    host, _ = hardware.simulated(1)
    with isolated() as e:
        history.commit(e, {(t - timedelta(days=x), None): [host] for x in [30, 91, 92, 93]})
        assert retention.job(e)["tables"]["host_metrics"]["eligible"] == 3
        with pytest.raises(ValueError):
            retention.job(e, execute=True, days=120)
        with e.connect() as c:
            c.exec_driver_sql("select pg_advisory_lock(723304)")
            with pytest.raises(RuntimeError):
                retention.job(e)
            c.exec_driver_sql("select pg_advisory_unlock(723304)")
        assert retention.job(e, execute=True, days=180, size=1, limit=2)["deleted"] == 2
        assert retention.job(e, execute=True, days=180)["deleted"] == 1
        with Session(e) as s:
            assert s.scalar(select(func.count()).select_from(HostMetric)) == 1
            assert (
                s.scalar(
                    select(func.count())
                    .select_from(AuditLog)
                    .where(AuditLog.action == "cleanup.batch")
                )
                == 3
            )


def test_csv_limits_roles_and_analytics(admin_client, employee_client, db, monkeypatch):
    base = "/api/v1/admin/"
    for url in ("metrics", "models/qwen3.8-27b", "usage/export", "requests"):
        assert employee_client.get(base + url).status_code == 403

    def send(body, mode="preview", digest=""):
        return admin_client.post(
            base + "users/import",
            files={"file": ("x.csv", ("username,display_name\n" + body).encode())},
            data={"mode": mode, "digest": digest},
        )

    bad = send("x,某人\nX,同名\na b,错误").json()
    assert len(bad["errors"]) == 2
    valid = "x,员工\ny,员工"
    ticket = send(valid).json()
    assert send(valid + "a", "commit", ticket["digest"]).status_code == 409
    from app.control import transfers
    from app.control.shared import Problem

    def abort_after_flush(session, *args, **kwargs):
        assert (
            session.scalar(
                select(func.count()).select_from(User).where(User.username.in_(("x", "y")))
            )
            == 2
        )
        raise Problem(409, "test_conflict", "fixture")

    with monkeypatch.context() as patch:
        patch.setattr(transfers, "audit", abort_after_flush)
        assert send(valid, "commit", ticket["digest"]).status_code == 409
    assert db.scalar(select(User).where(User.username.in_(("x", "y")))) is None
    mixed = "z,员工\nx,员工"
    pending = send(mixed).json()
    assert send(valid, "commit", ticket["digest"]).status_code == 200
    assert send(mixed, "commit", pending["digest"]).status_code == 409
    assert db.scalar(select(User).where(User.username == "z")) is None
    assert send(valid, "commit", ticket["digest"]).status_code == 409
    assert db.scalar(select(User).where(User.username == "x")).password_hash is None
    url = base + "models/qwen3.8-27b"
    current = admin_client.get(url).json()
    headers = {"If-Match": str(current["version"])}
    for code in [200, 412]:
        assert (
            admin_client.patch(
                url + "/limits", json={"max_concurrency": 2}, headers=headers
            ).status_code
            == code
        )
    assert admin_client.get(base + "metrics?range=7d").status_code == 200
    assert admin_client.get(base + "usage?group_by=all").status_code == 200
    assert admin_client.get(base + "usage/export").content.startswith(b"\xef\xbb\xbf")
    assert admin_client.get(base + "usage/export?from=2020-01-01&to=2022-01-01").status_code == 422
    from app.control.transfers import clean

    assert clean(" =X").startswith("'")


def test_source_boundaries_and_independent_health():
    import httpx

    async def run():
        def reply(r):
            if r.url.path == "/slow":
                raise httpx.ReadTimeout("fixture")
            return httpx.Response(200 if r.url.path == "/ok" else 503)

        assert all(h["status"] == "unchecked" for h in (await service.health("local")).values())
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            d = dict(
                await asyncio.gather(
                    *(service.probe(client, "http://test/" + k, k) for k in ("ok", "slow", "down"))
                )
            )
            assert [d[k]["status"] for k in ("ok", "slow", "down")] == [
                "healthy",
                "timeout",
                "unavailable",
            ]

    asyncio.run(run())
    at = now().replace(second=0, microsecond=0)
    host, rows = hardware.simulated(1)
    with isolated() as e, Session(e) as s:
        t = at - timedelta(minutes=2)
        history.commit(
            e,
            {
                (t, None): [host | {"disk_mount": "D:"}],
                (t, "GPU-x"): [rows[0] | {"gpu_uuid": "GPU-x"}],
            },
            "local",
        )
        assert len(history.history(s, at, "24h", "local")["points"]) == 2
        for source in ("server", "mock"):
            assert not history.history(s, at, "24h", source)["points"]
