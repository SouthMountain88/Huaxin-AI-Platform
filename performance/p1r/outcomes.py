"""Read only saved P1-R events. Never infer non-arrival from missing HTTP receipts."""

import csv
import json
import sys
from collections import defaultdict
from pathlib import Path


def reduce_events(events):
    db = {}
    stages = defaultdict(dict)
    calls = {}
    for e in events:
        if e["event"] in ("final_db", "database"):
            db.update({x["rid"]: x for x in e["rows"]})
        if e["event"] == "server":
            stages[e["cid"]][e["stage"]] = e
        if e["event"] == "request":
            calls[e["cid"]] = e
    output = []
    for e in events:
        if e["event"] not in ("gateway", "direct"):
            continue
        cid = e["cid"]
        direct = e["event"] == "direct"
        chain = stages[cid]
        rec = calls.get(cid, {})
        rid = chain.get("received", {}).get("rid", rec.get("rid"))
        row = db.get(rid, {})
        rejection = chain.get("rejected", {})
        why = row.get("error_type") or rejection.get("reason") or ""
        status = row.get("status") or (
            "direct_completed" if direct and rec.get("ok") else "unconfirmed"
        )
        if why == "client_disconnected" or why == "cancelled":
            status = "cancelled"
        layer = (
            "decode"
            if why.startswith("image_queue_")
            else "upstream"
            if why == "upstream_rate_limit" or chain.get("response", {}).get("http") == 429
            else "admission"
            if rejection.get("http") == 429
            else ""
        )
        http = rec.get("http")
        output.append(
            {
                "batch": e["batch"],
                "cid": cid,
                "rid": rid,
                "client": rec.get("error")
                or http
                or ("sdk_returned" if row.get("status") == "succeeded" else "unknown"),
                "gateway": "bypass"
                if direct
                else "received"
                if "received" in chain
                else "unconfirmed",
                "upstream": "responded"
                if "response" in chain or direct and http
                else "sent"
                if "sent" in chain
                else "not_sent"
                if rejection and "registered" not in chain
                else "unconfirmed",
                "upstream_http": http if direct else chain.get("response", {}).get("http"),
                "status": status,
                "layer": layer,
                "reason": why,
                "reserved_remaining": row.get("reserved_tokens"),
                "released": row.get("reserved_tokens") is None and status != "in_progress"
                if row
                else None,
                "source": row.get("token_source")
                if not direct
                else ("actual" if rec.get("tokens") is not None else "unknown"),
                "tokens": rec.get("tokens") if direct else row.get("total_tokens"),
                "input": rec.get("ip") if direct else row.get("input_tokens"),
                "output": rec.get("op") if direct else row.get("output_tokens"),
            }
        )
    return output


def export(path):
    rows = reduce_events(
        [json.loads(x) for x in path.read_bytes().splitlines(keepends=True) if x.endswith(b"\n")]
    )
    if rows:
        with path.with_suffix(".outcomes.csv").open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    return rows


if __name__ == "__main__":
    print(len(export(Path(sys.argv[1]))))
