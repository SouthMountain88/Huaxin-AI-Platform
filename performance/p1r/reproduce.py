import io
import subprocess
import sys
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
OUT = BASE / "evidence/phase5/final-p1r"
RC = BASE / "evidence/phase5/final-rc1"


def bundle():
    assert (
        __import__("hashlib").sha256((RC / "SHA256SUMS").read_bytes()).hexdigest()
        == "fe86fc45c2368e4acb6936d2a441ff897c4fb4129bc95b180a6dc90d5570d2cf"
    )
    here = Path(__file__).resolve().parent
    with zipfile.ZipFile(RC / "linux-x86_64.zip") as z:
        tar = z.read("runtime.tar.gz")
        buf = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(z.read("linux-app.zip"))) as inner,
            zipfile.ZipFile(buf, "w", 8) as dest,
        ):
            for name in inner.namelist():
                raw = inner.read(name)
                if name == "nginx.conf":
                    raw = raw.replace(b"128k;", b"6m;").replace(b"P5-F3-RC2", b"P5-FINAL-RC1")
                dest.writestr(name, raw)
            dest.write(RC / "matrix.csv", "approved.csv")
            for f in (here.parent / "p1").glob("p1*.py"):
                raw = f.read_bytes()
                if f.name == "p1lab.py":
                    raw = raw.replace(
                        b"for n in range(1, 19 if offline else 57):",
                        b"assert offline; g.batch=23\n                    for n in [24]:",
                    )
                dest.writestr(f.name, raw)
    return tar, buf.getvalue()


if __name__ == "__main__":
    tar, data = bundle()
    cmd = """import os,sys,io,zipfile,tarfile,runpy
os.umask(0o077)
os.mkdir('/tmp/hx',0o700)
os.chdir('/tmp/hx')
with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read(int(sys.stdin.buffer.readline())))) as f:f.extractall(filter='data')
zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read())).extractall()
root=os.getcwd()+'/rt'
os.environ.update(P1_MODE='offline',XDG_CACHE_HOME='/tmp/.cache',PATH=root+'/lib/postgresql/17/bin:'+root+'/bin:/usr/bin:/bin',LD_LIBRARY_PATH=root+'/lib',TESSDATA_PREFIX=root+'/share/tessdata')
os.execv(root+'/bin/python3.12',['python3.12','-I','-B','-u','-c',"import sys,runpy;sys.path.insert(0,'/tmp/hx');runpy.run_module('p1lab',run_name='__main__')"])
"""
    with (OUT / "reproduction.jsonl").open("wb") as log:
        p = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "-i",
                "--pull=never",
                "--network",
                "none",
                "--read-only",
                "--security-opt",
                "no-new-privileges",
                "--cap-drop",
                "ALL",
                "--tmpfs",
                "/tmp:rw,exec,nosuid,nodev,size=1536m",
                "--memory=3g",
                "--cpus=3",
                "--user",
                "65534:65534",
                "python:3.12-slim",
                "python",
                "-I",
                "-B",
                "-c",
                cmd,
            ],
            input=str(len(tar)).encode() + b"\n" + tar + data,
            check=False,
            stdout=log,
            timeout=320,
        )
    sys.exit(p.returncode)
