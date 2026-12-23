"""Build from RC1 allowlist, excluding live files and secrets."""

import json
import shutil
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify import BASE, RC, sha, verify

old = BASE / "evidence/phase5/final-rc1"
assert sha(old / "SHA256SUMS") == "fe86fc45c2368e4acb6936d2a441ff897c4fb4129bc95b180a6dc90d5570d2cf"
for s in (old / "SHA256SUMS").read_text().splitlines():
    h, n = s.split()
    assert sha(old / n) == h
RC.mkdir(exist_ok=True)
assert not (RC / "SEALED").exists()
src = json.loads((old / "manifest.json").read_text())["source"]
changed = {n for n, h in src.items() if sha(BASE / n) != h}
assert changed == {
    "backend/app/gateway/" + k + ".py" for k in ("admission", "protocol", "main", "extract")
} | {"CAPACITY_ASSESSMENT.md"}, changed
extra = ["backend/app/gateway/decode.py", "backend/tests/gateway/test_p1r.py"]
paths = sorted([*src, *extra])
with zipfile.ZipFile(RC / "source.zip", "w", 8) as z:
    for n in paths:
        z.write(BASE / n, n)
for n in ["windows.lock", "linux.lock", "package-lock.json", "build.zip", "final-defaults.json"]:
    shutil.copyfile(old / n, RC / n)
with (
    zipfile.ZipFile(old / "linux-app.zip") as z,
    zipfile.ZipFile(RC / "linux-app.zip", "w", 8) as dst,
):
    for n in z.namelist():
        dst.writestr(
            n, (BASE / "backend" / n).read_bytes() if "backend/" + n in changed else z.read(n)
        )
    dst.write(BASE / extra[0], "app/gateway/decode.py")
with (
    zipfile.ZipFile(old / "linux-x86_64.zip") as z,
    zipfile.ZipFile(RC / "linux-x86_64.zip", "w") as dst,
):
    for n in z.namelist():
        if n == "linux-app.zip":
            dst.write(RC / n, n)
        else:
            dst.writestr(
                n,
                z.read(n)
                .replace(sha(old / "linux-app.zip").encode(), sha(RC / "linux-app.zip").encode())
                .replace(b"P5-FINAL-RC1", b"P5-FINAL-RC2")
                if n.endswith(".py")
                else z.read(n),
            )
manifest = {
    "candidate": "P5-FINAL-RC2",
    "base": sha(old / "SHA256SUMS"),
    "source": {n: sha(BASE / n) for n in paths},
    "changed": sorted(changed),
    "added": extra,
    "head": "20261219_0002",
    "tables": 16,
}
(RC / "manifest.json").write_text(json.dumps(manifest, indent=2))
(RC / "SHA256SUMS").write_text(
    "".join(sha(p) + "  " + p.name + "\n" for p in sorted(RC.iterdir()) if p.name != "SHA256SUMS")
)
verify()
print(sha(RC / "SHA256SUMS"))
