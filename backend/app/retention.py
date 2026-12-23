"""Independent retention job. No request can start this job over HTTP."""

import argparse
import hashlib
import json
import logging
import time
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.control.shared import now
from app.db.models import ApiRequestLog as Log
from app.db.models import AuditLog, GpuMetric, HostMetric, SystemSettings, UserSession
from app.db.session import get_engine

LOCK = 723304


def fingerprint(row):
    body = json.dumps(
        {c.name: getattr(row, c.name) for c in Log.__table__.columns},
        sort_keys=True,
        default=str,
        separators=(",", ":"),
    )
    return hashlib.sha256(body.encode()).hexdigest()


def approved(manifest):
    if not manifest:
        return {}
    entries = manifest["rows"]
    raw = json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(raw).hexdigest()
    if not (
        manifest["archive_verified"] is True
        and manifest["restore_verified"] is True
        and manifest["release_approved"] is True
        and manifest["sha256"] == digest
        and manifest["count"] == len(entries)
        and manifest["archive_ref"]
        and 0 < len(entries) <= 20000
    ):
        raise ValueError("Archive evidence incomplete")
    return entries


def event(s, rid, action, info, error=None):
    s.add(
        AuditLog(
            request_id=rid,
            action=action,
            target_type="retention",
            target_id=str(rid),
            result="failure" if error else "success",
            error_type=error,
            after_data=info,
        )
    )


def job(engine, *, execute=False, days=None, manifest=None, size=1000, limit=20, seconds=600):
    if not (1 <= size <= 1000 and 1 <= limit <= 20 and 0 < seconds <= 600):
        raise ValueError("Invalid batch bounds")
    start = time.monotonic()
    run = uuid4()
    at = now()
    deleted = 0
    batches = 0
    with engine.connect() as conn:
        try:
            if not conn.scalar(sa.text("select pg_try_advisory_lock(:id)"), {"id": LOCK}):
                raise RuntimeError("Retention job already running")
            conn.commit()
            with Session(conn) as s:
                policy = s.get(SystemSettings, 1)
                version = policy.version
                retention = policy.log_retention_days
            if execute and retention != days:
                raise ValueError("Retention window not approved")
            evidence = approved(manifest)
            minute = at.replace(second=0, microsecond=0) - timedelta(days=90)
            session = at - timedelta(days=7)
            log = at - timedelta(days=retention)
            terminal = sa.and_(
                Log.created_at < log,
                Log.finished_at.is_not(None),
                Log.reserved_tokens.is_(None),
                sa.or_(
                    Log.status == "rejected",
                    sa.and_(
                        Log.status.in_(["succeeded", "failed", "timeout", "disconnected"]),
                        Log.token_source.in_(["actual", "estimated"]),
                    ),
                ),
                Log.error_type.is_distinct_from("gateway_restart"),
            )
            from uuid import UUID

            objects = [
                (GpuMetric, minute, GpuMetric.minute_at < minute, GpuMetric.minute_at),
                (HostMetric, minute, HostMetric.minute_at < minute, HostMetric.minute_at),
                (
                    UserSession,
                    session,
                    sa.or_(UserSession.expires_at < session, UserSession.revoked_at < session),
                    UserSession.expires_at,
                ),
                (
                    Log,
                    log,
                    sa.and_(terminal, Log.request_id.in_([UUID(x) for x in evidence])),
                    Log.created_at,
                ),
            ]
            result = {}

            def budget(s):
                left = seconds - (time.monotonic() - start)
                if left <= 0:
                    raise TimeoutError
                s.execute(
                    sa.text(f"SET LOCAL statement_timeout = {max(1, min(int(left * 1000), 10000))}")
                )
                s.execute(sa.text("SET LOCAL lock_timeout = 1500"))

            for t, cut, where, order in objects:
                name = t.__tablename__
                stmt = sa.select(t).where(where).order_by(order, *sa.inspect(t).primary_key)

                def valid(row):
                    return not isinstance(row, Log) or evidence.get(
                        str(row.request_id)
                    ) == fingerprint(row)

                with Session(conn) as s:
                    budget(s)
                    if t is Log:
                        count = sum(
                            valid(r) for r in s.scalars(stmt.execution_options(yield_per=500))
                        )
                    else:
                        count = s.scalar(sa.select(sa.func.count()).select_from(t).where(where))
                    result[name] = {"cutoff": cut.isoformat(), "eligible": count, "deleted": 0}
                    if t is Log:
                        result[name]["before_archive_check"] = s.scalar(
                            sa.select(sa.func.count()).select_from(Log).where(terminal)
                        )
                skipped = []
                while execute and count and batches < limit:
                    with Session(conn) as s, s.begin():
                        budget(s)
                        current = s.get(SystemSettings, 1, with_for_update={"read": True})
                        if current.version != version or current.log_retention_days != days:
                            raise ValueError("Policy changed")
                        query = stmt.where(Log.request_id.not_in(skipped)) if skipped else stmt
                        rows = s.scalars(query.limit(size).with_for_update()).all()
                        if not rows:
                            break
                        n = 0
                        for row in rows:
                            if not valid(row):
                                skipped.append(row.request_id)
                                continue
                            s.delete(row)
                            n += 1
                        budget(s)
                        event(
                            s,
                            run,
                            "cleanup.batch",
                            {
                                "table": name,
                                "cutoff": cut.isoformat(),
                                "batch": batches + 1,
                                "first": str(sa.inspect(rows[0]).identity),
                                "last": str(sa.inspect(rows[-1]).identity),
                                "deleted": n,
                                "version": version,
                                "archive_sha256": manifest["sha256"] if t is Log else None,
                            },
                        )
                        s.flush()
                        if time.monotonic() - start >= seconds:
                            raise TimeoutError
                    batches += 1
                    deleted += n
                    count -= n
                    result[name]["deleted"] += n
            data = {
                "run": str(run),
                "tables": result,
                "batches": batches,
                "deleted": deleted,
                "preview": not execute,
            }
            with Session(conn) as s, s.begin():
                event(s, run, "cleanup.run", data)
            return data
        except Exception as exc:
            conn.rollback()
            try:
                with Session(conn) as s, s.begin():
                    event(
                        s,
                        run,
                        "cleanup.run",
                        {"deleted": deleted, "batches": batches},
                        type(exc).__name__,
                    )
            except Exception:  # noqa: BLE001 - isolated failure boundary
                logging.getLogger(__name__).error("Retention audit unavailable %s", run)
            raise
        finally:
            # A dedicated physical connection must not return to the pool holding a lock.
            conn.invalidate()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--approved-days", type=int)
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    try:
        print(
            json.dumps(
                job(
                    get_engine(),
                    execute=args.apply,
                    days=args.approved_days,
                    manifest=json.loads(args.manifest.read_text(encoding="utf8"))
                    if args.manifest
                    else None,
                )
            )
        )
    except Exception as exc:  # noqa: BLE001 - sanitized CLI exit
        raise SystemExit("Retention stopped: " + type(exc).__name__) from None
