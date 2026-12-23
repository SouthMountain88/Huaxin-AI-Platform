"""Local offline integration only. Sends no project environment, DB or credentials to Docker."""

import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

root = Path.cwd()
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
    for f in ("app", "phase5", "alembic", "configs", "scripts", "tests"):
        for p in (root / "backend" / f).rglob("*"):
            if (
                p.is_file()
                and "__pycache__" not in p.parts
                and p.suffix in {".py", ".json", ".mako", ".yaml"}
            ):
                z.write(p, p.relative_to(root / "backend").as_posix())
    z.write("backend/alembic.ini", "alembic.ini")
    z.write("evidence/phase5/performance-final/E61.pdf", "E61.pdf")
    z.write("evidence/phase5/performance-final/F61.pdf", "F61.pdf")
    z.write("deploy/rc2-nginx.conf", "nginx.conf")
    z.write("evidence/phase5/performance-final/matrix.json", "matrix.json")
    with zipfile.ZipFile("evidence/phase5/rc-f3/real-ui.zip") as ui:
        for p in ui.namelist():
            z.writestr("ui/" + p, ui.read(p))
portable = "--portable" in sys.argv
cmd = """import os,zipfile,io,sys,runpy
os.umask(0o077)
os.environ['XDG_CACHE_HOME']='/tmp/.cache'
os.mkdir('/tmp/hx',0o700)
os.chdir('/tmp/hx')
if len(sys.argv)>2:
    import tarfile
    with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read(int(sys.stdin.buffer.readline())))) as f:
        f.extractall(filter="data")
    zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read())).extractall()
    root=os.getcwd()+"/rt"
    os.environ.update(PATH=root+"/lib/postgresql/17/bin:"+root+"/bin:/usr/bin:/bin",LD_LIBRARY_PATH=root+"/lib",TESSDATA_PREFIX=root+"/share/tessdata")
    os.execv(root+"/bin/python3.12",["python3.12","-I","-B","-c","import sys,runpy;sys.path.insert(0,'/tmp/hx');runpy.run_module('scripts.'+sys.argv[1],run_name='__main__')",sys.argv[1]])
zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read())).extractall()
sys.path.insert(0,'/tmp/hx')
runpy.run_module('scripts.'+sys.argv[1],run_name='__main__')
"""
kind = sys.argv[1]
assert kind in ("rc2_ocr", "rc2_rehearsal")
payload = buf.getvalue()
if portable:
    tar = Path("evidence/phase5/rc2/linux-x86_64.tar.gz").read_bytes()
    payload = str(len(tar)).encode() + b"\n" + tar + payload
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
        "/tmp:rw,exec,nosuid,nodev,size=1280m"
        if portable
        else "/tmp:rw,noexec,nosuid,nodev,size=768m",
        "--memory=2g",
        "--cpus=2",
        *(["--user", "65534:65534", "python:3.12-slim"] if portable else ["huaxin-rc2:lab"]),
        "python",
        "-I",
        "-B",
        "-c",
        cmd,
        kind,
        *(["portable"] if portable else []),
    ],
    input=payload,
    stdout=subprocess.PIPE,
    timeout=240,
    check=False,
)
print(p.stdout.decode("utf8")[-1600:])
p.check_returncode()
evidence = Path("evidence/phase5/rc2")
evidence.mkdir(exist_ok=True)
(evidence / (kind + ("-portable" if portable else "") + ".json")).write_text(
    json.dumps(json.loads(p.stdout.splitlines()[-1]), indent=2, ensure_ascii=False), encoding="utf8"
)
