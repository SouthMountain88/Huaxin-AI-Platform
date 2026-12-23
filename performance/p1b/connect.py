"""Single attended operation. Never imports or starts the old test controller."""

import hashlib
import json
import shlex
import subprocess
import sys
import threading

from pack import bundle
from verify import OUT, sha

REMOTE = r"""
import sys,os,hashlib,io,socket,subprocess,signal,zipfile,tarfile,tempfile,json,time
from pathlib import Path
os.umask(0o077)
if not os.geteuid() or os.uname().machine!='x86_64':raise SystemExit(2)
def snapshot():
    value=subprocess.check_output(['systemctl','show','huaxin-ai@llm','huaxin-ai@embedding','huaxin-ai@reranker','nginx','-p','Id,MainPID,NRestarts,ActiveState,Restart,DropInPaths,ActiveEnterTimestamp'],text=True,timeout=4)
    import urllib.request,urllib.error
    urls=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    states=[]
    for p in [8010,8001,8002,8000]:
        try:
            with urls.open('http://127.0.0.1:'+str(p)+('/health' if p!=8000 else '/v1/models'),timeout=3) as r:states.append(r.status)
        except urllib.error.HTTPError as exc:states.append(exc.code)
    return dict(services=value,health=states)
def emit(**data):print(json.dumps(data),flush=True)
before=snapshot()
emit(event="before",**before)
if before["services"].count("ActiveState=active")!=4 or before['health']!=[200,200,200,401]:raise SystemExit(3)
ports=(18580,18581,18582,18584,15435)
def free():
    for port in ports:
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            s.bind(('127.0.0.1',port))
free()
def read_exact(n,h):
    data=bytearray()
    while len(data)<n:
        block=os.read(0,min(262144,n-len(data)))
        if not block:raise EOFError
        data.extend(block)
    if hashlib.sha256(data).hexdigest()!=h:raise ValueError()
    return data
with tempfile.TemporaryDirectory(prefix='hx-p1-',dir='/tmp') as tmp:
    emit(event='transfer')
    rt=tmp+'/rt'
    with tarfile.open(fileobj=io.BytesIO(read_exact(int(sys.argv[1]),sys.argv[2]))) as f:f.extractall(tmp,filter="data")
    with zipfile.ZipFile(io.BytesIO(read_exact(int(sys.argv[3]),sys.argv[4]))) as z:z.extractall(tmp)
    emit(event='onsite')
    if os.read(0,1)!=b'Y':raise SystemExit(4)
    env=dict(HOME=tmp,TMPDIR=tmp,LANG='C.UTF-8',PATH=rt+'/lib/postgresql/17/bin:'+rt+'/bin:/usr/bin:/bin',LD_LIBRARY_PATH=rt+'/lib',TESSDATA_PREFIX=rt+'/share/tessdata',XDG_CACHE_HOME=tmp+'/.cache',OMP_THREAD_LIMIT='1',P1_MODE='attended')
    worker=subprocess.Popen([rt+'/bin/python3.12','-I','-B','-u','-c',"import runpy,sys,os;sys.path.insert(0,os.getcwd());runpy.run_module('p1lab',run_name='__main__')"],env=env,cwd=tmp)
    def stop(*args):
        Path(tmp,'stop').touch()
    for sig in (signal.SIGHUP,signal.SIGINT,signal.SIGTERM):signal.signal(sig,stop)
    try:
        code=worker.wait(timeout=max(1,min(10700,1797745966.9142027+10700-time.time())))
    finally:
        if worker.poll() is None:
            stop()
            worker.wait(timeout=75)
        pg=Path(tmp,"pg")
        if (pg/'postmaster.pid').is_file():subprocess.run([rt+'/lib/postgresql/17/bin/pg_ctl','-D',str(pg),'stop','-m','fast'],env=env,timeout=40,check=True)
        path=Path(tmp,'p1-ledger.jsonl')
        if path.exists():emit(event='ledger_seal',digest=hashlib.sha256(path.read_bytes()).hexdigest(),count=len(path.read_text().splitlines()))
free()
after=snapshot()
emit(event='after',removed=not os.path.exists(tmp),ports_free=True,unchanged=after==before,code=code,**after)
sys.exit(code or int(after!=before))
"""


def main():
    if (
        sys.argv[1:] != ["--continue-8"]
        or not sys.stdin.isatty()
        or not sys.stdout.isatty()
    ):
        sys.exit("Interactive console required")
    if (OUT / "live-b.jsonl").exists():
        sys.exit("Session exists. Do not repeat.")
    import time

    if (
        sha(OUT / "live.jsonl")
        != "58afda0fbe769df6d289b821a6605468107ad47d44eadbf6c89357ba44574217"
        or time.time() >= 1797745966.9142027 + 9900
    ):
        sys.exit("Invalid original receipt or expired window")
    tar, data = bundle()
    if not (OUT / "verified-b.json").exists():
        sys.exit("Missing offline gate")
    verified = json.loads((OUT / "verified-b.json").read_text())
    for name, h in verified.items():
        if sha(__import__("pathlib").Path(__file__).with_name(name)) != h:
            sys.exit("Changed test harness")
    remote = shlex.join(
        [
            "/usr/bin/python3",
            "-I",
            "-B",
            "-u",
            "-c",
            REMOTE,
            str(len(tar)),
            hashlib.sha256(tar).hexdigest(),
            str(len(data)),
            hashlib.sha256(data).hexdigest(),
        ]
    )
    cmd = (
        "if pgrep -u nobody >/dev/null; then exit 16; fi; exec runuser -u nobody -- "
        + remote
    )
    args = [
        "ssh.exe",
        "-T",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ClearAllForwardings=yes",
        "-o",
        "ConnectTimeout=10",
        "-o",
        "ServerAliveInterval=5",
        "-o",
        "ServerAliveCountMax=2",
        "root@192.168.10.100",
        cmd,
    ]
    with (
        subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p,
        (OUT / "live-b.jsonl").open("xb", buffering=0) as log,
    ):
        done = threading.Event()
        prompt = threading.Event()
        state = {}
        lock = threading.Lock()

        def send(value):
            with lock:
                p.stdin.write(value)
                p.stdin.flush()

        def pulse():
            while not done.wait(1):
                try:
                    send(b"PING\n")
                except OSError:
                    return

        def reader():
            try:
                for raw in p.stdout:
                    try:
                        val = json.loads(raw)
                    except ValueError:
                        continue
                    if not isinstance(val, dict) or "event" not in val:
                        continue
                    log.write(raw)
                    ev = val["event"]
                    if ev in ("transfer", "onsite", "prompt"):
                        state["pending"] = True
                        state["ask"] = val
                        prompt.set()
                    elif ev == "monitor" and not state.get("pending"):
                        print(
                            "监护",
                            val["batch"],
                            "温度",
                            val["temperatures"],
                            "KV",
                            round(val["kv_peak"], 3),
                            "运行/等待",
                            val["queues"],
                            flush=True,
                        )
                    elif ev in (
                        "open",
                        "close",
                        "halt",
                        "before",
                        "after",
                        "end",
                        "unsafe",
                        "last",
                        "stop",
                    ):
                        print(val, flush=True)
            finally:
                done.set()
                prompt.set()

        threading.Thread(target=reader, daemon=True).start()
        try:
            while not done.is_set():
                import msvcrt

                while not prompt.wait(0.2):
                    if (
                        state.get("started")
                        and msvcrt.kbhit()
                        and msvcrt.getwch().lower() == "x"
                    ):
                        send(b"STOP\n")
                        done.wait(120)
                        return p.wait()
                prompt.clear()
                if done.is_set():
                    break
                ask = state["ask"]
                if ask["event"] == "transfer":
                    print("传输隔离包，尚未开始计时")
                    send(tar)
                    send(data)
                elif ask["event"] == "onsite":
                    if (
                        input(
                            "确认业务空闲并在场监护，输入 CONTINUE 沿用原窗口从第8批继续，其他输入退出："
                        ).strip()
                        != "CONTINUE"
                    ):
                        send(b"N")
                        break
                    send(b"Y")
                    state["started"] = True
                    state["pending"] = False
                    threading.Thread(target=pulse, daemon=True).start()
                else:
                    n = ask["batch"]
                    r = ask["row"]
                    print(
                        f"第 {n}/56 批 {r['scene']} 并发 {r['concurrency']}，推理最多 {r['inference']} 次。"
                    )
                    while not done.is_set():
                        ans = input(
                            f"待执行批次 {n}，确认现场空闲后输入 {n} 并回车（空行或 X 停止）> "
                        ).strip()
                        if ans in ("", "X", "x"):
                            send(b"STOP\n")
                            done.wait(120)
                            return p.wait()
                        if ans == str(n):
                            break
                        print("输入不匹配，尚未发送。")
                    if done.is_set():
                        break
                    state["pending"] = False
                    send(f"GO {n} {ask['nonce']}\n".encode())
        except (KeyboardInterrupt, EOFError, BrokenPipeError):
            try:
                send(b"STOP\n")
            except OSError:
                pass
        finally:
            print("等待安全收尾，请勿重跑。")
            done.wait(120)
            done.set()
        return p.wait()


if __name__ == "__main__":
    sys.exit(main())
