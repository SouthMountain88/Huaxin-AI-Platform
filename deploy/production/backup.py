"""Logical backup plus referenced private payloads, validated in a separate database."""

import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import psycopg
from psycopg import sql

B = Path("/data/huaxin")
ROOT = B / "backups"
pg = B / "current/rt/lib/postgresql/17/bin"
os.umask(0o077)


def conn(name):
    return psycopg.connect(dbname=name, user="hxpg", host="/run/hxpg", port=15435, autocommit=True)


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def inventory(db):
    rev = db.execute("select version_num from alembic_version").fetchone()[0]
    tables = db.execute(
        "select count(*) from information_schema.tables where table_schema='public' and table_type='BASE TABLE' and table_name!='alembic_version'"
    ).fetchone()[0]
    if (
        rev not in ("20261220_0003", "20261221_0004", "20261221_0005", "20261221_0006")
        or tables
        != {"20261220_0003": 17, "20261221_0004": 19, "20261221_0005": 19, "20261221_0006": 19}[rev]
    ):
        raise ValueError("Unexpected schema")
    if not db.execute(
        "select count(*) from users where role='admin' and disabled_at is null and deleted_at is null"
    ).fetchone()[0]:
        raise ValueError("No active administrator")
    rows = [
        (uid.hex + ".json", h, n)
        for uid, h, n in db.execute("select id,checksum,stored_bytes from conversation_attachments")
    ]
    counts = list(
        db.execute(
            "select (select count(*) from users),(select count(*) from conversation_messages),(select count(*) from api_request_logs)"
        ).fetchone()
    )
    if tables == 19:
        counts.extend(
            db.execute(
                "select (select count(*) from office_jobs),(select count(*) from office_files)"
            ).fetchone()
        )
        for uid, kind, h, n, valid in db.execute("""
            SELECT f.id,f.kind,f.checksum,f.stored_bytes,
                j.status='succeeded' AND
                CASE WHEN f.version=1 THEN f.id=f.series_id
                ELSE p.series_id=f.series_id AND p.version=f.version-1
                AND pj.conversation_id=j.conversation_id AND p.kind=f.kind END
            FROM office_files f JOIN office_jobs j ON j.id=f.job_id
            LEFT JOIN office_files p ON p.id=f.parent_id
            LEFT JOIN office_jobs pj ON pj.id=p.job_id"""):
            if kind not in ("original", "result") or not valid:
                raise ValueError("Invalid version chain")
            rows.append((f"office/{kind}/{uid.hex}", h, n))
        if db.execute("""select 1 from office_jobs j left join office_files f on f.job_id=j.id
                left join conversation_messages m on j.message_id=m.id
                where (j.status='succeeded' and f.id is null) or j.conversation_id<>m.conversation_id limit 1""").fetchone():
            raise ValueError("Inconsistent office reference")
    if (
        rev in ("20261221_0005", "20261221_0006")
        and db.execute("""
        SELECT 1 FROM office_jobs j
        WHERE j.status='succeeded' AND j.tool='office.compose'
          AND (j.params->'formats') IS DISTINCT FROM
            (SELECT jsonb_agg(split_part(f.name,'.',-1) ORDER BY f.slot)
             FROM office_files f WHERE f.job_id=j.id AND f.kind='result')
        LIMIT 1""").fetchone()
    ):
        raise ValueError("Incomplete office deliverables")
    return sorted(rows), counts, rev


def copy_assets(source, destination, rows):
    import re

    for relative, h, n in rows:
        if not re.fullmatch(
            r"(?:[0-9a-f]{32}\.json|office/(?:original|result)/[0-9a-f]{32})", relative
        ):
            raise ValueError("Invalid object")
        src = source / relative
        dst = destination / relative
        if src.resolve() != src.absolute() or dst.resolve() != dst.absolute():
            raise ValueError("Indirect path")
        dst.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with src.open("rb") as r, dst.open("xb") as w:
            shutil.copyfileobj(r, w)
        if dst.stat().st_size != n or sha(dst) != h:
            raise ValueError("Damaged private file")


def snapshot():
    import fcntl

    guard = (ROOT / ".lock").open("a")
    fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
    stamp = datetime.datetime.now(datetime.UTC)
    name = stamp.strftime("hx-%Y%m%dT%H%M%SZ")
    stage = ROOT / (name + ".part")
    stage.mkdir()
    assets = stage / "private"
    assets.mkdir()
    target = "hxrestore_" + os.urandom(6).hex()
    args = ["-h", "/run/hxpg", "-p", "15435", "-U", "hxpg"]

    def as_pg(*cmd, **opts):
        return subprocess.run(
            [
                "/usr/sbin/runuser",
                "-u",
                "hxpg",
                "--",
                "env",
                "LD_LIBRARY_PATH=/data/huaxin/current/rt/lib",
                *cmd,
            ],
            check=True,
            **opts,
        )

    with (stage / "platform.dump").open("xb") as dump:
        as_pg(pg / "pg_dump", *args, "-Fc", "hxplatform", stdout=dump)
    with (stage / "platform.dump").open("rb") as dump:
        rows, counts, rev = json.loads(
            as_pg(
                sys.executable, "-I", "-B", __file__, target, stdin=dump, stdout=subprocess.PIPE
            ).stdout
        )
    copy_assets(B / "private", assets, rows)
    commit(stage, rows, counts, stamp, name, rev)


def restore(target):
    import pwd
    import re

    assert (
        re.fullmatch("hxrestore_[a-f0-9]{12}", target)
        and os.getuid() == pwd.getpwnam("hxpg").pw_uid
    )
    args = ["-h", "/run/hxpg", "-p", "15435", "-U", "hxpg"]
    with conn("postgres") as admin:
        admin.execute(sql.SQL("create database {}").format(sql.Identifier(target)))
        try:
            subprocess.run([pg / "pg_restore", *args, "--exit-on-error", "-d", target], check=True)
            with conn(target) as restored:
                result = inventory(restored)
        finally:
            admin.execute(sql.SQL("drop database {}").format(sql.Identifier(target)))
    print(json.dumps(result))


def commit(stage, rows, counts, stamp, name, rev):
    summary = {
        "dump": sha(stage / "platform.dump"),
        "files": len(rows),
        "counts": counts,
        "revision": rev,
        "verified": True,
    }
    (stage / "verified.json").write_text(json.dumps(summary))
    stage.rename(ROOT / name)
    print(name, summary, flush=True)
    snapshots = sorted(
        (
            x
            for x in ROOT.glob("hx-????????T??????Z")
            if not x.is_symlink() and (x / "verified.json").is_file()
        ),
        reverse=True,
    )
    for old in snapshots[7:]:
        if old.resolve().parent == ROOT and old.stat().st_mtime < stamp.timestamp() - 30 * 86400:
            shutil.rmtree(old)


if __name__ == "__main__":
    assert __debug__
    if len(sys.argv) > 1:
        sys.exit(restore(sys.argv[1]))
    assert os.getuid() == 0
    snapshot()
