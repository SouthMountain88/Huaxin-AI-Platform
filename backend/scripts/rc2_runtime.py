"""Emit the platform-only Linux payload from a clean build container (binary stdout)."""

import re
import subprocess
import sys
import tarfile
from pathlib import Path

items = {}
libs = set()


def add(p, name):
    if not p.is_file() or "__pycache__" in p.parts or p.suffix in (".pyc", ".a"):
        return
    items[name] = p
    if str(p).endswith(".so") or p.parent.name in ("bin", "sbin"):
        libs.add(str(p))


def tree(source, rel):
    path = Path(source)
    for p in path.rglob("*"):
        add(p, rel + "/" + str(p.relative_to(path)))


tree("/usr/local/lib/python3.12", "rt/lib/python3.12")
tree("/usr/lib/postgresql/17/lib", "rt/lib/postgresql/17/lib")
tree("/usr/share/postgresql/17", "rt/share/postgresql/17")
tree("/usr/share/tesseract-ocr/5/tessdata", "rt/share/tessdata")
for name in ["postgres", "pg_dump", "pg_restore", "createdb", "pg_ctl", "initdb"]:
    add(Path("/usr/lib/postgresql/17/bin", name), "rt/lib/postgresql/17/bin/" + name)
for path in [
    "/usr/local/bin/python3.12",
    "/usr/bin/tesseract",
    "/usr/sbin/nginx",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
]:
    add(Path(path), "rt/bin/" + Path(path).name)
# Standard glibc and the kernel driver are supplied by the host.
for i in range(0, len(libs), 64):
    out = subprocess.run(
        ["ldd", *sorted(libs)[i : i + 64]], capture_output=True, text=True, check=False
    ).stdout
    for n, p in re.findall(r"\s(\S+) => (/\S+) \(", out):
        if (
            re.match(r"lib(c|dl|m|pthread|resolv|rt|util|mvec|anl)\.so\.", n)
            or "site-packages" in p
        ):
            continue
        items["rt/lib/" + n] = Path(p)
for p in Path("/usr/share/doc").glob("*/copyright"):
    items["rt/licenses/" + p.parent.name] = p
with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz", compresslevel=2) as bundle:
    for name, p in sorted(items.items()):
        item = tarfile.TarInfo(name)
        item.size = p.stat().st_size
        item.mode = 0o700 if "/bin/" in name else 0o600
        with p.open("rb") as f:
            bundle.addfile(item, f)
