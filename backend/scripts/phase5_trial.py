"""Consume ONE separately approved direct / gateway / proxy batch. No SSH or installation."""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.gateway.protocol import parse
    from phase5.measure import Batch, Window
    from phase5.plan import manifest

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approved-window", type=Path)
    parser.add_argument("--telemetry", type=Path)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--execute-one-batch", action="store_true")
    args = parser.parse_args()
    if not args.execute_one_batch:
        print(json.dumps(manifest()["totals"]))
        print("PLAN ONLY. Sent 0.")
        return
    if not all((args.approved_window, args.telemetry, args.evidence)):
        parser.error("Review record, current telemetry and a NEW output file are required")
    approval = Window(args.approved_window)
    fields = parse(approval.file.read_bytes())
    os.umask(0o077)

    def watch():
        return parse(args.telemetry.read_bytes())

    with args.evidence.open("x", encoding="utf8") as out:

        def append(item):
            out.write(json.dumps(item, allow_nan=False) + "\n")
            out.flush()

        trial = Batch(
            fields["location"], fields["link"], fields["workload"], fields["tier"], watch, append
        )
        approval.verify(trial)
        keys = (
            ()
            if trial.link == "direct"
            else tuple(os.environ.pop(f"HX_PHASE5_TEMP_KEY_{lane}") for lane in range(trial.tier))
        )
        result = asyncio.run(trial.run(keys, window=approval))
        append({"batch": result})
        print(json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001 - redact any credential or server detail
        raise SystemExit(
            "STOP. Inspect local evidence; do not retry. " + type(exc).__name__
        ) from None
