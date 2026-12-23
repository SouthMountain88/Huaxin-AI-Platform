"""Round-trip the local, empty Phase 1 test database into a disposable database."""

import os
import secrets
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from init_local import docker

NAME = "huaxin-v11-test-pg"
SOURCE = "huaxin_v11_test"


def query(db, sql):
    return docker(
        "exec", NAME, "psql", "-XAt", "-U", SOURCE, "-d", db, "-v", "ON_ERROR_STOP=1", "-c", sql
    )


def snapshot(db):
    return query(
        db,
        """SELECT version_num,
        (SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tablename<>'alembic_version'),
        (SELECT string_agg(model_id,',' ORDER BY model_id) FROM models),
        (SELECT default_key_ttl_days FROM system_settings WHERE id=1),
        (SELECT count(*) FROM users), (SELECT count(*) FROM audit_logs)
        FROM alembic_version""",
    )


def verify():
    if os.getenv("DOCKER_HOST") or not docker(
        "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"
    ).startswith(("npipe://", "unix://")):
        raise RuntimeError("Local Docker only")
    if docker("inspect", "--format", '{{index .Config.Labels "huaxin.v11"}}', NAME) != "test":
        raise RuntimeError("Only the labelled test fixture may be backed up.")
    original = snapshot(SOURCE)
    if not original.startswith("20261221_0006|19|"):
        raise RuntimeError("Unexpected migration or table count")
    dump = subprocess.run(
        ["docker", "exec", NAME, "pg_dump", "-Fc", "-U", SOURCE, SOURCE],
        check=True,
        capture_output=True,
    ).stdout
    target = "hx_restore_" + secrets.token_hex(12)
    docker("exec", NAME, "createdb", "-U", "postgres", "-O", SOURCE, target)
    try:
        subprocess.run(
            [
                "docker",
                "exec",
                "-i",
                NAME,
                "pg_restore",
                "-U",
                SOURCE,
                "--exit-on-error",
                "--no-owner",
                "-d",
                target,
            ],
            input=dump,
            check=True,
            capture_output=True,
        )
        if snapshot(target) != original:
            raise RuntimeError("Restored metadata differs from source")
        print("Restore verified:", original)
    finally:
        # Only the fresh database created by this invocation can reach this block.
        docker("exec", NAME, "dropdb", "-U", "postgres", target)


if __name__ == "__main__":
    verify()
