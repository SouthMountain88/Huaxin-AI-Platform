"""Run the collector or maintenance CLI with Python safe path enabled."""

import runpy
import sys
from pathlib import Path

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in {"monitor", "retention"}:
        raise SystemExit("Usage: python operations.py monitor | retention [options]")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    job = sys.argv.pop(1)
    if job == "monitor" and len(sys.argv) != 1:
        raise SystemExit("Configure monitoring with HX_MONITOR_MODE and HX_MONITOR_DISK")
    runpy.run_module(
        "app.monitor.service" if job == "monitor" else "app.retention", run_name="__main__"
    )
