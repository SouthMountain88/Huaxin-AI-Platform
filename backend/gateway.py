"""Phase 2 local launchers. Always one worker and loopback-only."""

import argparse
import os
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import uvicorn

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["mock", "gateway", "control"])
    args = parser.parse_args()
    os.environ["HX_ENV"] = "test"
    os.environ["HX_FRONTEND_ORIGIN"] = "http://127.0.0.1:18283"
    module, port = {
        "mock": ("app.gateway.mock", 18210),
        "gateway": ("app.gateway.main", 18280),
        "control": ("app.main", 18282),
    }[args.mode]
    with socket.socket() as check:
        check.bind(("127.0.0.1", port))
    uvicorn.run(
        module + ":app",
        host="127.0.0.1",
        port=port,
        workers=1,
        proxy_headers=False,
        access_log=False,
        server_header=False,
    )
