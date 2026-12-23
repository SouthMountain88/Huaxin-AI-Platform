import hashlib
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
RC = BASE / "evidence/phase5/final-rc2"
OUT = BASE / "evidence/phase5/final-p1r2"


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def verify():
    if sha(RC / "SHA256SUMS") != "4092cbf61df7f9c0b9019e25ec0dc42f3287cedd57dbebd00712fdfacb50980a":
        raise ValueError("RC2 manifest")
    for row in (RC / "SHA256SUMS").read_text().splitlines():
        h, name = row.split()
        if sha(RC / name) != h:
            raise ValueError(name)
    for name in ("linux-x86_64.zip", "linux-app.zip", "source.zip", "build.zip"):
        if zipfile.ZipFile(RC / name).testzip():
            raise ValueError(name)
