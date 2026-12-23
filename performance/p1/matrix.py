"""Build the approval sheet only. No network, scheduler, model or database access."""

import csv
import json
from pathlib import Path

rows = []
for n in (1, 5, 10, 20, 30):

    def add(scene, path, transactions, infer, probes, input_cap, output_cap, seconds):
        rows.append(
            dict(
                batch=len(rows) + 1,
                concurrency=n,
                scene=scene,
                path=path,
                transactions=transactions,
                inference=infer,
                tokenize=probes,
                input_tokens=input_cap,
                output_tokens=output_cap,
                total_tokens=min(input_cap + output_cap, 16384 * infer),
                wall_seconds=seconds,
            )
        )

    if n == 1:
        add("warm-sdk", "gateway", 4, 4, 4, 4096, 128, 90)
    for path in ("direct", "gateway", "proxy"):
        add("short", path, n, n, 0 if path == "direct" else n, 256 * n, 128 * n, 60)
    if n <= 20:
        add("medium", "proxy", n, n, n, 2048 * n, 256 * n, 90)
    if n <= 10:
        add("long", "proxy", n, n, n, 12288 * n, 256 * n, 120)
        add("one-image", "api", n, n, n, 3072 * n, 128 * n, 90)
        add("three-image", "api", n, n, n, 8192 * n, 128 * n, 90)
        for scene in ("embedding", "rerank"):
            add(scene, "gateway", n, n, 0, 1024 * n, 0, 60)
        add("pipeline", "proxy", n, 3 * n, n, 4096 * n, 128 * n, 120)
    if n <= 5:
        add("five-image", "api", n, n, n, 14336 * n, 128 * n, 120)
        add("thinking", "proxy", n, n, n, 512 * n, 512 * n, 90)
        add("long-output", "proxy", n, n, n, 512 * n, 1024 * n, 120)
    if n == 1:
        add("maximum", "web", 1, 1, 4, 16383, 16384, 90)
        add("ocr-doc", "web", 2, 2, 36, 32256, 512, 150)
        add("history", "web", 3, 3, 60, 48384, 768, 150)
        add("summary", "web", 1, 3, 96, 46336, 2048, 180)
    if n in (5, 10, 20):
        k = n // 5
        add("web-service", "mixed", n, n + 2 * k, 6 * n, 9728 * k, 1024 * k, 150)
    if n == 10:
        for _ in range(5):
            add("steady", "proxy", 30, 30, 30, 30 * 256, 30 * 128, 180)
out = Path(__file__).resolve().parent
with (out / "matrix.csv").open("w", encoding="utf-8-sig", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
total = {k: sum(r[k] for r in rows) for k in list(rows[0])[4:]}
total.update(
    batches=len(rows),
    calls=total["inference"] + total["tokenize"],
    tokenizer_input_ceiling=total["tokenize"] * 16384,
    authorized=False,
    real_calls=0,
    window=None,
    planned_seconds=total["wall_seconds"] + len(rows) * 45 + 1800,
)
assert max(r["concurrency"] for r in rows) == 30 and all(
    r["wall_seconds"] <= 180 for r in rows
)
(out / "budget.json").write_text(json.dumps(total, indent=2))
print(total)
