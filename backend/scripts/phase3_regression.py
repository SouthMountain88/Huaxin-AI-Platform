import os
import pathlib
import socket
import subprocess
import sys
import tempfile

root = pathlib.Path(__file__).resolve().parents[2]
(root / ".local").mkdir(exist_ok=True)
b = root / "backend"
f = root / "frontend"
python = b / ".venv/Scripts/python.exe"
port_map = {
    18210: 18320,
    18280: 18380,
    18282: 18382,
    18283: 18383,
    18284: 18384,
    18465: 18466,
    723302: 723392,
}
for p in list(port_map.values())[:-1]:
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", p))
env = dict(os.environ, HX_ENV="test", PYTHONDONTWRITEBYTECODE="1")
assert not env.get("HX_DATABASE_URL")


def copy(source, dest, changes=None):
    dest.parent.mkdir(exist_ok=True, parents=True)
    s = source.read_bytes()
    for a, z in (port_map | (changes or {})).items():
        s = s.replace(str(a).encode(), str(z).encode())
    dest.write_bytes(s)


with tempfile.TemporaryDirectory(dir=root / ".local", prefix="p3_check_") as td:
    temp = pathlib.Path(td)
    isolated = temp / "backend"
    for folder in ["app", "tests", "alembic", "phase5"]:
        for path in (b / folder).rglob("*.py"):
            changes = {}
            if path.name == "config.py" and path.parent.name == "core":
                changes = {
                    "BASE = Path(__file__).resolve().parents[2]": "BASE = Path("
                    + repr(str(b))
                    + ")"
                }
            copy(path, isolated / path.relative_to(b), changes)
    for name in [
        "manage.py",
        "gateway.py",
        "pyproject.toml",
        "alembic.ini",
        "configs/models.yaml",
        "configs/models.phase2r.yaml",
        "configs/phase5.json",
        "configs/attachments.json",
    ]:
        copy(b / name, isolated / name)
    if "PROXY" in sys.argv:
        copy(root / "deploy/phase5-nginx.conf", isolated / "phase5-nginx.conf")
        subprocess.run(
            [
                python,
                "-I",
                "-B",
                "-c",
                "import sys;sys.path.insert(0,'.');from phase5.proxy import main_test;main_test()",
            ],
            check=True,
            cwd=isolated,
            env=dict(env, HX_PHASE5_EVIDENCE=str(root / "evidence/phase5")),
        )
    if "PYTEST" in sys.argv:
        print("Run backend on remapped ports", port_map, flush=True)
        code = subprocess.call(
            [python, "-m", "pytest", "-q", "--tb=short", "--basetemp", str(temp / "pytest")],
            cwd=isolated,
            env=env,
        )
        if code:
            sys.exit(code)
    if "CHROME" in sys.argv:
        with tempfile.TemporaryDirectory(dir=f, prefix="p3_check_") as ft:
            cf = pathlib.Path(ft)
            copy(f / "playwright.config.ts", cf / "playwright.config.ts")
            copy(
                f / "tests/setup.ts",
                cf / "tests/setup.ts",
                {
                    "'.venv/Scripts/python.exe'": repr(python.as_posix()),
                    "'../backend'": repr(isolated.as_posix()),
                },
            )
            for path in (f / "tests/e2e").rglob("*.ts"):
                copy(path, cf / path.relative_to(f), {"../.local/": temp.as_posix() + "/"})
            code = subprocess.call(
                [
                    "node.exe",
                    str(f / "node_modules/@playwright/test/cli.js"),
                    "test",
                    "-c",
                    str(cf / "playwright.config.ts"),
                    "--output",
                    str(temp / "test-results"),
                ]
                + (["admin.spec.ts"] if "ADMIN" in sys.argv else [])
                + (["workspace.spec.ts"] if "WORKSPACE" in sys.argv else []),
                cwd=f,
                env=env,
            )
            if code:
                sys.exit(code)
print("isolated regression finished")
