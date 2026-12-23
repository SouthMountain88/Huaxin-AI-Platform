import csv
import json
import shutil
import tempfile
import time
from pathlib import Path

from p1gate import Gate, Halt, safety
from verify import OUT, RC, verify


def sample():
    return dict(
        healthy=True,
        authorized=True,
        idle_window=True,
        gpu3_idle=True,
        sample_time=time.time(),
        preemptions_delta=0,
        kv_peak=0.1,
        temperatures=[35] * 4,
        waiting_growth_seconds=0,
        idle=True,
    )


def refuse(fn):
    try:
        fn()
    except (Halt, FileExistsError):
        return
    raise ValueError("failed open")


def run():
    v = verify()
    tests = []
    for key, val in dict(
        healthy=False,
        authorized=False,
        idle_window=False,
        gpu3_idle=False,
        sample_time=time.time() - 11,
        preemptions_delta=1,
        kv_peak=0.9,
        temperatures=[30, 80, 35, 31],
        waiting_growth_seconds=10,
    ).items():
        refuse(lambda: safety(sample() | {key: val}))
        tests.append(key)

    def gate(root):
        return Gate(root, sample, lambda x: None, time.monotonic())

    for test in [
        "window",
        "skip",
        "no approval",
        "batch timeout",
        "drain",
        "unexpected stop",
        "replay",
        "extra probe",
        "extra inference",
        "token overflow",
        "global cap",
        "unknown",
        "ledger",
    ]:
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            shutil.copyfile(RC / "matrix.csv", root / "approved.csv")
            g = gate(root)
            if test == "window":
                g.deadline = time.monotonic() + 50
                refuse(lambda: g.begin(1, "GO 1"))
            elif test == "skip":
                refuse(lambda: g.begin(2, "GO 2"))
            elif test == "no approval":
                refuse(lambda: g.begin(1, ""))
            else:
                g.begin(1, "GO 1")
                if test == "batch timeout":
                    g.ends = 0
                    refuse(g.guard)
                if test == "unexpected stop":
                    (root / "stop").touch()
                    refuse(g.guard)
                if test == "replay":
                    g.submit()
                    refuse(lambda: gate(root))
                if test == "extra probe":
                    for _ in range(4):
                        g.debit("tokenize")
                    refuse(lambda: g.debit("tokenize"))
                if test == "global cap":
                    g.probes = 810
                    refuse(lambda: g.debit("tokenize"))
                if test == "token overflow":
                    g.submit()
                    refuse(lambda: g.reserve(4097, 1, "test"))
                if test == "ledger":
                    g.file.close()
                    refuse(g.submit)
                if test in ("drain", "extra inference", "unknown"):
                    for i in range(4):
                        g.submit()
                        g.reserve(100, 10, i)
                    if test == "drain":
                        refuse(lambda: g.close(False, 400))
                    if test == "extra inference":
                        refuse(g.submit)
                    if test == "unknown":
                        refuse(lambda: g.close(True, 0))
            g.file.close()
            tests.append(test)
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        shutil.copyfile(RC / "matrix.csv", root / "approved.csv")
        g = gate(root)
        with (OUT / "effective.csv").open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=list(g.rows[0]))
            writer.writeheader()
            writer.writerows(g.rows)
        for r in g.rows:
            n = r["batch"]
            g.begin(n, f"GO {n}")
            for _ in range(r["tokenize"]):
                g.debit("tokenize")
            for j in range(r["inference"]):
                g.debit("direct" if r["path"] == "direct" else "gateway")
                count = r["inference"]
                ip = r["input_tokens"] // count + int(j < r["input_tokens"] % count)
                op = r["output_tokens"] // count + int(
                    j >= count - r["output_tokens"] % count
                )
                g.reserve(ip, min(op, 16384 - ip), j)
            g.close(True, g.charge)
        assert (g.inference, g.probes, g.reserved) == (592, 810, 1030272)
        refuse(lambda: g.begin(57, "GO 57"))
        g.file.close()
        tests.append("full 56 rows virtual debits")
    print(len(tests), "passed")
    (OUT / "interlocks.json").write_text(
        json.dumps(
            dict(passed=tests, real_calls=0, simulation=True, verification=v), indent=2
        )
    )


if __name__ == "__main__":
    run()
