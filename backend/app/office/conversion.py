"""Local offline export adapter. One cgroup per conversion, no mounts or daemon credentials in the worker."""

import socket
import struct
import subprocess
import sys
import time
import uuid

from .capacity import OUTPUT_BYTES

IMAGE = "sha256:f6a14d2a63af93e5b4755b8b0c810ae1b52ae4b194391c49924a045078b1d95f"
SCRIPT = """set -eu
export HOME=/tmp/home LC_ALL=C.UTF-8
mkdir /tmp/home
cd /tmp
cat > source.pptx
timeout -k 2 26 soffice -env:UserInstallation=file:///tmp/profile --headless --nologo --nodefault --norestore --convert-to pdf source.pptx >&2
test "$(stat -c %s source.pdf)" -le HX_MAX_BYTES
cat source.pdf
"""


CALC = """set -eu
export HOME=/tmp/home LC_ALL=C.UTF-8
mkdir /tmp/home /tmp/checked
cd /tmp
cat > audit.xlsx
timeout -k 2 26 soffice -env:UserInstallation=file:///tmp/profile --headless --nologo --nodefault --norestore --convert-to xlsx --outdir checked audit.xlsx >&2
test "$(stat -c %s checked/audit.xlsx)" -le HX_MAX_BYTES
cat checked/audit.xlsx
"""


def export(folder, stop, seconds, memory, *, calc=False):
    from app.gateway.protocol import Reject

    name = "hx-office-" + uuid.uuid4().hex
    source = folder / ("audit.xlsx" if calc else "out.pptx")
    dest = folder / ("checked.xlsx" if calc else "out.pdf")
    deadline = time.monotonic() + seconds
    if sys.platform == "linux":
        return isolated(source, dest, deadline, stop, calc)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    command = [
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "--name",
        name,
        "--network=none",
        "--cpus=2",
        "--memory",
        str(min(1024 << 20, memory)),
        "--memory-swap",
        str(min(1024 << 20, memory)),
        "--pids-limit=100",
        "--read-only",
        "--user=65534:65534",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,nodev,size=256m,mode=1777",
        "-i",
        IMAGE,
        "sh",
        "-c",
        (CALC if calc else SCRIPT).replace("HX_MAX_BYTES", str(OUTPUT_BYTES)),
    ]
    if stop.is_set():
        raise Reject(409, "cancelled")
    with (
        source.open("rb") as src,
        dest.open("xb") as out,
        subprocess.Popen(
            command, stdin=src, stdout=out, stderr=subprocess.DEVNULL, creationflags=flags
        ) as proc,
    ):
        try:
            while proc.poll() is None:
                if stop.wait(0.08):
                    raise Reject(409, "cancelled")
                if time.monotonic() >= deadline:
                    raise Reject(408, "task_timeout")
            if proc.returncode:
                raise Reject(422, "conversion_failed")
        finally:
            if proc.poll() is None or proc.returncode:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                subprocess.run(
                    ["docker", "rm", "-f", name],
                    timeout=8,
                    capture_output=True,
                    check=False,
                    creationflags=flags,
                )
                result = subprocess.run(
                    ["docker", "ps", "-aq", "--filter", "name=^/" + name + "$"],
                    timeout=8,
                    capture_output=True,
                    check=False,
                    creationflags=flags,
                )
                if result.returncode or result.stdout.strip():
                    raise Reject(503, "converter_cleanup_failed")


def isolated(source, dest, deadline, stop, calc):
    """Connection lifetime is the cancellation lease for the isolated converter."""
    from app.gateway.protocol import Reject

    def check():
        if stop.is_set():
            raise Reject(409, "cancelled")
        if time.monotonic() >= deadline:
            raise Reject(408, "task_timeout")

    check()
    size = source.stat().st_size
    if not 0 < size <= 50 << 20:
        raise Reject(413, "conversion_failed")
    try:
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(0.2)
            conn.connect("/run/hx-v11-office.sock")
            pending = memoryview(
                struct.pack("!cI", b"X" if calc else b"P", size) + source.read_bytes()
            )
            while pending:
                check()
                try:
                    sent = conn.send(pending)
                except TimeoutError:
                    continue
                if not sent:
                    raise OSError
                pending = pending[sent:]
            data = bytearray()
            length = 4
            while len(data) < length:
                check()
                try:
                    part = conn.recv(min(length - len(data), 65536))
                except TimeoutError:
                    continue
                if not part:
                    raise OSError
                data.extend(part)
                if len(data) == 4:
                    length = 4 + int.from_bytes(data, "big")
                    if not 4 < length <= OUTPUT_BYTES + 4:
                        raise OSError
            check()
            with dest.open("xb") as out:
                out.write(data[4:])
    except OSError as exc:
        raise Reject(422, "conversion_failed") from exc
