# ruff: noqa: UP017
"""Phase 3-R short sampling harness, Python standard library plus installed project probes."""

import csv
import http.client
import importlib.metadata
import json
import os
import platform
import runpy
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

MODELS = {8010: "qwen3.8-27b", 8001: "qwen3-embedding-4b", 8002: "qwen3-reranker-0.6b"}
UNITS = ["huaxin-ai@" + name for name in ("llm", "embedding", "reranker")] + ["nginx"]
FIELDS = "index,uuid,name,driver_version,memory.total,memory.used,utilization.gpu,utilization.memory,temperature.gpu,power.draw,power.limit"


def at():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def run(*args):
    try:
        return subprocess.check_output(
            args, text=True, stderr=subprocess.DEVNULL, timeout=4
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def smi():
    stamp = at()
    lines = run("nvidia-smi", "--query-gpu=" + FIELDS, "--format=csv,noheader,nounits")
    return {
        "at": stamp,
        "end": at(),
        "rows": list(
            csv.DictReader(
                (lines or "").splitlines(), fieldnames=FIELDS.split(","), skipinitialspace=True
            )
        ),
    }


def health(port, model):
    result = {"at": at()}
    for endpoint in ("/health", "/v1/models", "/version"):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            conn.request("GET", endpoint)
            resp = conn.getresponse()
            result[endpoint] = resp.status
            if endpoint == "/health" and resp.status != 200:
                break
            if endpoint == "/version" and resp.status == 200:
                version = json.loads(resp.read(1024)).get("version")
                if isinstance(version, str) and version.replace(".", "").isdigit():
                    result["vllm_version"] = version
            if endpoint == "/v1/models" and resp.status == 200:
                matches = [
                    row for row in json.loads(resp.read(65536))["data"] if row.get("id") == model
                ]
                result["matched"] = len(matches)
                if len(matches) == 1 and isinstance(matches[0].get("max_model_len"), int):
                    result["max_model_len"] = matches[0]["max_model_len"]
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
            result["error"] = "unavailable"
        finally:
            conn.close()
    return result


def state():
    units = {}
    for unit in UNITS:
        vals = run(
            "systemctl",
            "show",
            unit,
            "-p",
            "ActiveState,SubState,MainPID,NRestarts,ActiveEnterTimestampMonotonic,ControlGroup",
        )
        fields = dict(line.split("=", 1) for line in (vals or "").splitlines() if "=" in line)
        group = fields.pop("ControlGroup", "")
        if group.startswith("/system.slice/") and ".." not in group:
            try:
                fields["pids"] = sorted(
                    map(int, Path("/sys/fs/cgroup" + group + "/cgroup.procs").read_text().split())
                )
            except (OSError, ValueError):
                pass
        units[unit] = fields
    return {
        "at": at(),
        "units": units,
        "gpu": smi(),
        "cpu": run("getconf", "_NPROCESSORS_ONLN"),
        "cpu_name": next(
            (
                s.split(":", 1)[1].strip()
                for s in Path("/proc/cpuinfo").read_text().splitlines()
                if s.startswith("model name")
            ),
            None,
        ),
        "gpu_processes": run(
            "nvidia-smi",
            "--query-compute-apps=gpu_uuid,pid,used_memory",
            "--format=csv,noheader,nounits",
        ),
        "memory": run("free", "-b"),
        "data": run("df", "-B1", "--output=size,used,avail,pcent,target", "/data"),
        "listeners": run(
            "ss",
            "-H",
            "-lnt",
            "( sport = :8010 or sport = :8001 or sport = :8002 or sport = :8000 )",
        ),
        "endpoints": {model: health(port, model) for port, model in MODELS.items()},
    }


def capture(source):
    if platform.system() != "Linux" or "192.168.10.100/" not in (
        run("ip", "-o", "-4", "addr", "show") or ""
    ):
        raise SystemExit("Cannot confirm target IPv4. Stopping.")
    os.environ["LC_ALL"] = "C"
    out = {
        "start": at(),
        "target": "192.168.10.100",
        "os": platform.freedesktop_os_release().get("PRETTY_NAME")
        if hasattr(platform, "freedesktop_os_release")
        else "Linux",
        "kernel": platform.release(),
        "python": platform.python_version(),
        "modules": {},
        "samples": [],
        "before": state(),
    }
    for dist in ("psutil", "nvidia-ml-py", "vllm"):
        try:
            out["modules"][dist] = importlib.metadata.version(dist)
        except importlib.metadata.PackageNotFoundError:
            out["modules"][dist] = None
    d = None
    try:
        import psutil  # noqa: F401
        import pynvml

        if sys.version_info < (3, 11):  # noqa: UP036 - remote Python may differ
            out["stopped"] = "requires Python >= 3.11"
            return out
        if not all(
            x.get("ActiveState") == "active" and x.get("SubState") == "running"
            for x in out["before"]["units"].values()
        ) or not all(x.get("/health") == 200 for x in out["before"]["endpoints"].values()):
            out["stopped"] = "initial service check"
            return out
        with tempfile.TemporaryDirectory(prefix="hx3r-", dir="/tmp") as d:
            path = Path(d) / "hardware.py"
            path.write_text(source, encoding="utf8")
            probe = runpy.run_path(str(path))
            start = time.monotonic()
            for i in range(31):
                due = start + 5 * i
                if time.monotonic() > due + 4:
                    out["stopped"] = "sample overrun"
                    break
                time.sleep(max(0, due - time.monotonic()))
                sample = {"at": at()}
                cards, count = probe["devices"](pynvml)
                sample.update(cards=cards, count=count, device_end=at())
                if i in (0, 12, 24, 30):
                    sample["smi"] = smi()
                host = probe["host"]("/data")
                host.pop("hostname", None)
                sample.update(host=host, end=at())
                out["samples"].append(sample)
                if len(cards) != 4 or count != 4:
                    out["stopped"] = "device count"
                    break
                if i in (0, 12, 24, 30):
                    print(f"Phase 3-R: {i + 1}/31", file=sys.stderr, flush=True)
    except Exception as e:  # noqa: BLE001 - only report the error class
        out["stopped"] = type(e).__name__
        if isinstance(e, ImportError):
            out["missing_import"] = e.name
    finally:
        out["temp_removed"] = not Path(d).exists() if d else None
        out["after"] = state()
        out["end"] = at()
    return out


def find_python(notes):
    # Identify only the Python site-packages roots mapped by the three approved services.
    # No command line, environment, memory contents or service configuration are read.
    import re

    candidates = []
    for unit in UNITS[:3]:
        pid = run("systemctl", "show", unit, "-p", "MainPID", "--value")
        if not pid or not pid.isdigit() or int(pid) <= 1:
            continue
        proc = Path("/proc") / pid
        try:
            with (proc / "maps").open() as lines:
                for line in lines:
                    m = re.search(r"\s(/[\w./-]+)/lib(?:64)?/python3\.\d+/site-packages/", line)
                    if m:
                        pair = (Path(m.group(1)), proc.stat().st_uid, proc.stat().st_gid)
                        if pair not in candidates:
                            candidates.append(pair)
        except OSError:
            continue
    for root, uid, gid in candidates:
        exe = root / "bin/python"
        if not exe.is_file() or not (
            (root / "pyvenv.cfg").is_file() or (root / "conda-meta").is_dir()
        ):
            continue
        if not any(root.glob("lib/python3.*/site-packages/vllm/__init__.py")):
            continue
        notes.append(str(exe))
        if uid != os.geteuid() and os.geteuid() != 0:
            continue
        if any(
            p.stat().st_uid not in (0, uid) or p.stat().st_mode & 2
            for p in (root, *root.parents, exe.parent, exe)
        ):
            continue
        return exe, uid, gid
    return None


def use_service(program):
    if platform.system() != "Linux" or "192.168.10.100/" not in (
        run("ip", "-o", "-4", "addr", "show") or ""
    ):
        raise SystemExit("Cannot confirm target IPv4. Stopping.")
    notes = []
    match = find_python(notes)
    output = None
    if match:
        exe, uid, gid = match
        # A service-owned interpreter must run only as its existing account.
        identity = {"user": uid, "group": gid, "extra_groups": []} if uid != os.geteuid() else {}
        try:
            result = subprocess.run(
                [str(exe), "-I", "-B", "-"],
                input=program.encode(),
                stdout=subprocess.PIPE,
                check=True,
                **identity,
            )
            output = json.loads(result.stdout)
            output["service_python"] = str(exe)
        except (OSError, ValueError, subprocess.CalledProcessError):
            pass
    if output is None:
        output = capture("")
        output["stopped"] = "No verified vLLM virtualenv. Specify --python."
    output["candidate_interpreters"] = notes
    if (
        not output["samples"]
        and (
            output.get("missing_import")
            or output["stopped"].startswith(("No verified", "requires Python"))
        )
        and all(
            s.get("ActiveState") == "active" and s.get("SubState") == "running"
            for s in output["after"]["units"].values()
        )
        and all(h.get("/health") == 200 for h in output["after"]["endpoints"].values())
    ):
        # Independent, explicitly labelled CLI evidence. Never mark this as NVML.
        print(
            "NVML probe unavailable. Collecting independent nvidia-smi and OS samples.",
            file=sys.stderr,
        )
        output["cli_samples"] = []
        schedule = time.monotonic()
        for i in range(31):
            due = schedule + i * 5
            if time.monotonic() > due + 4:
                break
            time.sleep(max(0, due - time.monotonic()))
            row = smi()
            row["memory"] = run("free", "-b")
            row["data"] = run("df", "-B1", "--output=size,used,avail,pcent,target", "/data")
            with Path("/proc/stat").open() as f:
                row["cpu_ticks"] = list(map(int, f.readline().split()[1:9]))
            row["end"] = at()
            output["cli_samples"].append(row)
            if len(row["rows"]) != 4:
                break
            if i in (0, 12, 24, 30):
                print(f"CLI: {i + 1}/31", file=sys.stderr, flush=True)
        output["after"] = state()
        output["end"] = at()
    print(json.dumps(output, allow_nan=False))


# Local entry point. Only the collector definitions above and hardware.py go to Ubuntu.
def main():
    import argparse
    import hashlib
    import re

    p = argparse.ArgumentParser()
    p.add_argument("--python", default="python3")
    p.add_argument("--user", default="root")
    p.add_argument("--collect", action="store_true")
    p.add_argument("--service-python", action="store_true")
    args = p.parse_args()
    if not re.fullmatch(
        r"(?:/(?:[A-Za-z0-9_.-]+/)*)?python(?:3(?:\.\d+)?)?", args.python
    ) or not re.fullmatch("[A-Za-z0-9_][A-Za-z0-9_.-]*", args.user):
        p.error("Use an absolute Python path or python3 and an approved SSH username")
    script = Path(__file__).resolve()
    root = script.parents[2]
    source = (root / "backend/app/monitor/hardware.py").read_text(encoding="utf8")
    probe = script.read_text(encoding="utf8").split("# Local entry point.")[0]
    program = probe + "\nprint(json.dumps(capture(" + ascii(source) + "),allow_nan=False))\n"
    compile(program, "phase3r", "exec")
    if args.service_python:
        program = probe + "\nuse_service(" + ascii(program) + ")\n"
        compile(program, "service", "exec")
    if not args.collect:
        print("Checked collector payload locally. No SSH connection.")
        return
    data = subprocess.run(
        [
            "ssh.exe",
            "-T",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            "UpdateHostKeys=no",
            "-o",
            "ClearAllForwardings=yes",
            "-o",
            "ForwardAgent=no",
            "-o",
            "ForwardX11=no",
            "-o",
            "ConnectTimeout=8",
            args.user + "@192.168.10.100",
            args.python,
            "-I",
            "-B",
            "-",
        ],
        input=program.encode("utf8"),
        stdout=subprocess.PIPE,
        timeout=300,
        check=True,
    )
    result = json.loads(data.stdout)
    if result["target"] != "192.168.10.100" or "after" not in result:
        raise SystemExit("No complete result envelope")
    result["hardware_sha256"] = hashlib.sha256(source.encode()).hexdigest()
    out = root / "evidence" / "phase3r"
    out.mkdir(exist_ok=True, parents=True)
    name = out / ("capture-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ".json")
    with name.open("x", encoding="utf8") as f:
        json.dump(result, f, allow_nan=False, indent=2)
    print(name)
    if result.get("service_python"):
        print("Interpreter", result["service_python"])
    print("Samples", len(result["samples"]), "Python", result["python"], result["modules"])
    if "cli_samples" in result:
        print("Independent CLI samples", len(result["cli_samples"]))
    if "stopped" in result:
        print("Stopped", result["stopped"], result.get("missing_import", ""))
        sys.exit(2)


if __name__ == "__main__":
    main()
