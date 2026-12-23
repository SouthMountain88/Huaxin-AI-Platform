"""Temporary single-owner S infrastructure. No model calls on startup."""

import hashlib
import os
import secrets
import subprocess
import threading
import time
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta

import uvicorn
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.orm import Session

from alembic import command

from .rc2 import configure
from .workbench import DB


@contextmanager
def service(app, port):
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            proxy_headers=False,
            ws="none",
            access_log=False,
            log_level="warning",
        )
    )
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    try:
        for _ in range(200):
            if server.started:
                yield
                return
            if not t.is_alive():
                break
            time.sleep(0.05)
        raise RuntimeError("readiness failure")
    finally:
        server.should_exit = True
        t.join(6)


def provision(engine, catalogue):
    from app.core.security import digest, hasher
    from app.db.models import (
        ApiKey,
        ApiKeyPermission,
        Model,
        SystemSettings,
        User,
        UserModelPermission,
    )

    with engine.begin() as db:
        if tuple(db.execute(text("SELECT current_database(),current_user")).one()) != (
            DB,
            DB,
        ) or db.scalar(text("select to_regclass('public.users')")):
            raise RuntimeError("Only an empty special-purpose database is allowed")
        config = Config("alembic.ini")
        config.attributes["connection"] = db
        command.upgrade(config, "head")
        if (
            db.scalar(
                text(
                    "select count(*) from pg_tables where schemaname='public' and tablename!='alembic_version'"
                )
            )
            != 17
        ):
            raise RuntimeError("Table count mismatch")
    keys = []
    accounts = []
    with Session(engine) as db, db.begin():
        s = db.get(SystemSettings, 1)
        s.global_max_concurrency = s.person_max_concurrency = 30
        s.default_max_concurrency = 1
        s.default_rpm = 120
        s.request_timeout_seconds = 45
        s.default_max_output_tokens = 16384
        s.default_max_input_bytes = 65536
        s.default_daily_tokens = s.default_monthly_tokens = 2007268
        for entry in catalogue.models:
            db.get(Model, entry.model_id).max_concurrency = 30 if entry.model_type == "llm" else 10
        for i in range(35):
            name = f"rc2_{i:02}"
            web = i >= 30
            password = secrets.token_urlsafe(24)
            u = User(
                username=name,
                display_name=name,
                role="employee" if web else "developer",
                password_hash=hasher.hash(password),
            )
            db.add(u)
            db.flush()
            models = [m.model_id for m in catalogue.models if m.model_type == "llm" or i < 10]
            db.add_all(UserModelPermission(user_id=u.id, model_id=m) for m in models)
            if web:
                accounts.append((name, password))
                continue
            raw = "hx_" + secrets.token_urlsafe(32)
            key = ApiKey(
                user_id=u.id,
                key_prefix=raw[:11],
                key_digest=digest(raw),
                name=name,
                expires_at=datetime.now(UTC) + timedelta(hours=4),
            )
            db.add(key)
            db.flush()
            db.add_all(ApiKeyPermission(api_key_id=key.id, model_id=m) for m in models)
            keys.append(raw)
    return keys, accounts


@contextmanager
def environment(root, gate):
    if (
        not root.is_absolute()
        or root.is_symlink()
        or root.stat().st_mode & 0o077
        or os.geteuid() == 0
    ):
        raise RuntimeError("Dedicated 0700 directory required")
    for name in ["private", "bootstrap", "run", "logs"]:
        (root / name).mkdir(mode=0o700)
    password = secrets.token_urlsafe(32)
    cfg = configure(password, root, gate)
    from psycopg import connect, sql

    from app.db.session import get_engine
    from app.gateway.main import build
    from app.main import app

    def run(*args):
        subprocess.run(args, check=True, stdout=subprocess.DEVNULL, timeout=40)

    with ExitStack() as stack:
        pg = str(root / "pg")
        run(
            "initdb",
            *(["-L", str(root / "rt/share/postgresql/17")] if (root / "rt").exists() else []),
            "-D",
            pg,
            "-U",
            "hx_owner",
            "--auth-local=trust",
            "--auth-host=scram-sha-256",
            "--encoding=UTF8",
            "--locale=C",
        )
        run(
            "pg_ctl",
            "-D",
            pg,
            "-l",
            str(root / "logs/pg.log"),
            "-o",
            f"-h 127.0.0.1 -p 15435 -k {root}/run -c log_statement=none -c log_min_error_statement=panic",
            "-w",
            "start",
        )
        stack.callback(run, "pg_ctl", "-D", pg, "stop", "-m", "fast")
        with connect(
            host=str(root / "run"), port=15435, dbname="postgres", user="hx_owner", autocommit=True
        ) as conn:
            conn.execute(
                sql.SQL("CREATE ROLE huaxin_p5_verify LOGIN PASSWORD {}").format(
                    sql.Literal(password)
                )
            )
            conn.execute("CREATE DATABASE huaxin_p5_verify OWNER huaxin_p5_verify")
        engine = get_engine()
        stack.callback(engine.dispose)
        keys, accounts = provision(engine, cfg.catalogue)
        cfg.verify(engine)
        stack.enter_context(service(build(engine), 18580))
        stack.enter_context(service(app, 18582))
        args = ["nginx", "-p", str(root) + "/", "-c", str(root / "nginx.conf"), "-e", "stderr"]
        run(*args, "-t")
        proxy = subprocess.Popen([*args, "-g", "daemon off;"])

        def stop():
            if proxy.poll() is None:
                proxy.terminate()
                proxy.wait(timeout=10)

        stack.callback(stop)
        time.sleep(0.35)
        if proxy.poll() is not None:
            raise RuntimeError("nginx failed")
        try:
            yield engine, keys, accounts
        finally:
            gate.paused = True
            with engine.begin() as db:
                for q in (
                    "update api_keys set disabled_at=now()",
                    "update user_sessions set revoked_at=now()",
                    "update users set disabled_at=now()",
                ):
                    db.execute(text(q))


def restore(root):
    import shutil

    from psycopg import connect

    env = dict(os.environ, PGHOST=str(root / "run"), PGUSER="hx_owner", PGPORT="15435")

    def pg(*args):
        subprocess.run(args, check=True, env=env, stdout=subprocess.DEVNULL, timeout=30)

    pg("pg_dump", "-Fc", "-f", str(root / "db.archive"), "huaxin_p5_verify")
    shutil.copytree(root / "private", root / "copy")
    pg("createdb", "hx_restore")
    pg("pg_restore", "-e", "-d", "hx_restore", str(root / "db.archive"))
    with connect(host=env["PGHOST"], port=15435, user="hx_owner", dbname="hx_restore") as db:
        assert (
            db.execute(
                "select count(*) from registration_requests where username='rc3.restore' and employee_no='R003' and status='pending' and password_hash like '$argon2%'"
            ).fetchone()[0]
            == 1
        )
        row = db.execute("select id,checksum from conversation_attachments").fetchone()
        assert (
            hashlib.sha256((root / "copy" / (row[0].hex + ".json")).read_bytes()).hexdigest()
            == row[1]
        )
        assert db.execute("select count(*) from conversation_messages").fetchone()[0] == 6
