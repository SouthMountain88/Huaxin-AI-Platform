"""Create a NEW local, loopback-only PostgreSQL database. Never attach to an existing DB."""

import argparse
import os
import secrets
import subprocess
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
TARGETS = {"dev": (17432, ".env"), "test": (17433, ".env.test")}


def docker(*args, **opts):
    return subprocess.run(
        ["docker", *args], check=True, capture_output=True, text=True, **opts
    ).stdout.strip()


def provision(mode):
    if os.getenv("DOCKER_HOST") or not docker(
        "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"
    ).startswith(("npipe://", "unix://")):
        raise SystemExit("Select a local Docker context without DOCKER_HOST.")
    port, filename = TARGETS[mode]
    destination = BASE / filename
    db = f"huaxin_v11_{mode}"
    name = f"huaxin-v11-{mode}-pg"
    found = docker("ps", "-a", "--filter", f"name=^/{name}$", "--format", "{{.Names}}")
    if found or destination.exists():
        raise SystemExit(
            f"Refusing to overwrite {name} or {filename}. Use your existing local environment."
        )
    password = secrets.token_urlsafe(32)
    # No secret in argv or source. The application role gets ownership of only this DB.
    env = {**os.environ, "POSTGRES_PASSWORD": secrets.token_urlsafe(40)}
    cid = docker(
        "run",
        "--pull=never",
        "-d",
        "--name",
        name,
        "--label",
        f"huaxin.v11={mode}",
        "-p",
        f"127.0.0.1:{port}:5432",
        "-e",
        "POSTGRES_PASSWORD",
        "postgres:17.12",
        env=env,
    )
    for _ in range(90):
        try:
            docker("exec", cid, "pg_isready", "-h", "127.0.0.1", "-U", "postgres")
            break
        except subprocess.CalledProcessError:
            time.sleep(1)
    else:
        raise SystemExit("PostgreSQL startup timed out.")
    docker(
        "exec",
        "-i",
        cid,
        "psql",
        "-X",
        "-U",
        "postgres",
        "-v",
        "ON_ERROR_STOP=1",
        input=f"CREATE ROLE {db} LOGIN PASSWORD '{password}';\nCREATE DATABASE {db} OWNER {db};\n",
    )
    with destination.open("x", encoding="utf8") as f:
        f.write(
            f"HX_ENV={mode}\nHX_DATABASE_URL=postgresql+psycopg://{db}:{password}@127.0.0.1:{port}/{db}\n"
        )
    print(f"Created {name} at 127.0.0.1:{port}, database={db}, settings={filename}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=TARGETS)
    try:
        provision(parser.parse_args().mode)
    except subprocess.CalledProcessError as exc:
        raise SystemExit(
            f"Docker operation {exc.cmd[1]} failed. Check local image, port and container status."
        ) from None
