import hashlib
import json
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
RC = BASE / "evidence/phase5/final-rc1"
OUT = BASE / "evidence/phase5/final-p1"


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def verify():
    if (
        sha(RC / "SHA256SUMS")
        != "fe86fc45c2368e4acb6936d2a441ff897c4fb4129bc95b180a6dc90d5570d2cf"
    ):
        raise ValueError("manifest")
    hashes = dict()
    for row in (RC / "SHA256SUMS").read_text().splitlines():
        h, name = row.split()
        if sha(RC / name) != h:
            raise ValueError(name)
        hashes[name] = h
    manifest = json.loads((RC / "manifest.json").read_text())
    for name, h in manifest["source"].items():
        if sha(BASE / name) != h:
            raise ValueError(name)
    for name, phrase in [
        ("regression.txt", "297 passed"),
        ("unit.txt", "32 passed"),
        ("e2e.txt", "19 passed"),
        ("migration.txt", "schema differences 0"),
    ]:
        if phrase not in (RC / name).read_text(encoding="utf8"):
            raise ValueError(name)
    if len(hashes) != 27 or manifest["tests"]["total"] != 348:
        raise ValueError("baseline")
    for name in hashes:
        if name.endswith(".zip") and zipfile.ZipFile(RC / name).testzip():
            raise ValueError(name)
    return dict(
        artifacts=len(hashes),
        source=len(manifest["source"]),
        tests=manifest["tests"],
        sha256=sha(RC / "SHA256SUMS"),
        matrix=hashes["matrix.csv"],
    )


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    data = verify()
    print(data)
    (OUT / "verification.json").write_text(json.dumps(data, indent=2))
