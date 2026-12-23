"""Read-only, also runnable directly on Linux without a database or platform."""

import math
import os
import platform
import socket
import time
from contextlib import suppress
from datetime import UTC
from pathlib import Path

import psutil


def safe(fn):
    try:
        return fn()
    except Exception:  # noqa: BLE001 - isolated failure boundary
        return None


def numeric(n, limit=1e16):
    if isinstance(n, (int, float)) and math.isfinite(n) and 0 <= n <= limit:
        return n
    return None


def gpu(n, i):
    device = n.nvmlDeviceGetHandleByIndex(i)

    def get(name):
        return safe(lambda: getattr(n, "nvmlDeviceGet" + name)(device))

    def watts(name):
        v = numeric(get(name))
        return None if v is None else v / 1000

    uid = get("UUID")
    if not uid:
        raise ValueError("missing GPU UUID")
    # Legacy NVML used can include driver reservations. nvidia-smi reports
    # them separately. Use one v2 snapshot, never a per-card constant.
    mem = safe(lambda: n.nvmlDeviceGetMemoryInfo(device, version=n.nvmlMemory_v2))
    total = numeric(getattr(mem if mem is not None else get("MemoryInfo"), "total", None))
    free = numeric(getattr(mem, "free", None))
    reserved = numeric(getattr(mem, "reserved", None))
    used = None
    if total and free is not None and reserved is not None and free + reserved <= total:
        used = total - free - reserved
    util = get("UtilizationRates")
    procs = get("ComputeRunningProcesses")
    return {
        "gpu_index": i,
        "gpu_uuid": str(uid),
        "gpu_name": get("Name") or "Unknown",
        "memory_total_bytes": total,
        "memory_used_bytes": used,
        "memory_reserved_bytes": reserved,
        "memory_pct": 100 * used / total if used is not None and total else None,
        "utilization_pct": numeric(getattr(util, "gpu", None), 100),
        "controller_pct": numeric(getattr(util, "memory", None), 100),
        "temperature_c": safe(lambda: n.nvmlDeviceGetTemperature(device, n.NVML_TEMPERATURE_GPU)),
        "power_w": watts("PowerUsage"),
        "power_limit_w": watts("PowerManagementLimit"),
        "processes": None
        if procs is None
        else [{"pid": p.pid, "used_bytes": numeric(p.usedGpuMemory)} for p in procs],
    }


def devices(n=None):
    if n is None:
        import pynvml as n
    n.nvmlInit()
    try:
        result = {}
        count = n.nvmlDeviceGetCount()
        for i in range(count):
            row = safe(lambda i=i: gpu(n, i))
            if row:
                result[row["gpu_uuid"]] = row
        return list(result.values()), count
    finally:
        with suppress(Exception):
            n.nvmlShutdown()


def host(mount):
    vm = psutil.virtual_memory()
    disk = (
        safe(lambda: psutil.disk_usage(mount))
        if mount != "/data" or os.path.ismount(mount)
        else None
    )
    cpu = platform.processor()
    if platform.system() == "Linux":
        cpu = safe(
            lambda: next(
                s.split(":", 1)[1].strip()
                for s in Path("/proc/cpuinfo").read_text().splitlines()
                if s.startswith("model name")
            )
        )
    return {
        "hostname": socket.gethostname(),
        "cpu_name": cpu,
        "logical": psutil.cpu_count(),
        "cpu_pct": psutil.cpu_percent(interval=0.15),
        "memory_total_bytes": vm.total,
        "memory_used_bytes": vm.total - vm.available,
        "memory_available_bytes": vm.available,
        "memory_pct": vm.percent,
        "disk_mount": mount,
        "disk_total_bytes": getattr(disk, "total", None),
        "disk_used_bytes": getattr(disk, "used", None),
        "disk_pct": getattr(disk, "percent", None),
        "uptime_s": int(time.time() - psutil.boot_time()),
    }


def simulated(t):
    gib = 1024**3
    cards = []
    for i in range(4):
        wave = math.sin(t / 74 + i) + math.sin(t / 23 + i) * 0.3
        load = round(48 + wave * 23 + i * 4) if i != 3 else 0
        used = int((21 + wave * 2 - i) * gib) if i != 3 else 2 * 1024**2
        cards.append(
            {
                "gpu_uuid": f"MOCK-{i}",
                "gpu_index": i,
                "gpu_name": "RTX 5090",
                "utilization_pct": load,
                "memory_total_bytes": 32 * gib,
                "memory_used_bytes": used,
                "memory_pct": used / 32 / gib * 100,
                "temperature_c": round(32 + load * 0.45),
                "power_w": round(18 + load * 4.6),
                "power_limit_w": 575,
                "controller_pct": load // 2,
                "processes": [
                    {"pid": 800 + i * 10 + j, "used_bytes": used // (2 if i == 2 else 1)}
                    for j in range((1, 1, 2, 0)[i])
                ],
            }
        )
    return {
        "hostname": "hx-mock-01",
        "cpu_name": "Xeon · 模拟",
        "logical": 128,
        "cpu_pct": round(28 + math.sin(t / 50) * 11, 1),
        "memory_total_bytes": 500 * gib,
        "memory_available_bytes": 340 * gib,
        "memory_used_bytes": 160 * gib,
        "memory_pct": 32,
        "disk_mount": "mock:/data",
        "disk_total_bytes": 5000 * gib,
        "disk_used_bytes": 1700 * gib,
        "disk_pct": 34,
        "uptime_s": 382719,
    }, cards


if __name__ == "__main__":
    import http.client
    import importlib.metadata
    import json
    from datetime import datetime

    print(
        datetime.now(UTC).isoformat(),
        importlib.metadata.version("psutil"),
        importlib.metadata.version("nvidia-ml-py"),
    )
    print(json.dumps(host("/data")))
    print(json.dumps(devices()))
    for port in (8010, 8001, 8002):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            c.request("GET", "/health")
            print(port, c.getresponse().status)
        finally:
            c.close()
