"""One human-released batch in an already monitored Linux S environment. No CLI loop."""

import asyncio
import json
import time
from uuid import uuid4

import httpx
from sqlalchemy import text

from .measure import Batch, Stop, Window
from .rc2 import ROWS, Interlock
from .rc2_web import API, MODEL, SITE, history, login, ok, stream, upload


class Performance(Interlock):
    """Import only a settled low-frequency run. No restart after an uncertain result."""

    def __init__(self, folder, inspect, receipt):
        rows = [json.loads(x) for x in receipt.read_text(encoding="utf8").splitlines()]
        done = next(r for r in rows if r.get("phase") == "settled")
        log = next(r["debits"] for r in rows if "debits" in r)
        if (
            not done.get("restore")
            or not rows[-1].get("same_services")
            or not rows[-1].get("removed")
            or done["daily"][0] != 7
            or log[-1]["inference"] != 7
            or [e["batch"] for e in log if e["kind"] == "close"] != [1, 14]
            or not 5 <= log[-1]["tokenize"] <= 30
            or log[-1]["total"] != 7 + log[-1]["tokenize"]
        ):
            raise Stop("incomplete low-frequency evidence")
        super().__init__(folder, inspect)
        self.batch = 1
        self.drained = True
        self.inference = 7
        self.probes = log[-1]["tokenize"]
        self.total = 7 + self.probes
        self.record("carry")

    def next_number(self):
        return 15 if self.batch == 13 else self.batch + 1


def web_single(root, account, group):
    with httpx.Client(base_url=SITE, trust_env=False, headers={"Origin": SITE}, timeout=15) as c:
        login(c, account)
        body = {"model": MODEL, "thread": {"submission": str(uuid4())}, "stream": True}
        if group == "G":
            body["messages"] = [{"role": "user", "content": "你" * 15840 + "请只回复收到。"}]
            snap = ok(c.post(API + "context", json=body)).json()
            if (
                not 15000 < snap["prompt_tokens"] < 16384
                or snap["max_tokens"] != 16384 - snap["prompt_tokens"]
            ):
                raise Stop("unexpected effective maximum")
            event, _ = stream(c, body)
            return [event | {"effective_max": snap["max_tokens"]}]
        file = upload(c, "F61.pdf", (root / "F61.pdf").read_bytes())
        body.update(
            messages=[{"role": "user", "content": "总结全文，分点简述。"}],
            attachments=[{"id": file["id"]}],
        )
        task = ok(c.post(API + "context", json=body)).json()
        if task["requests"] != 3 or task["strategy"] != "summary":
            raise Stop("unexpected number of summary calls")
        events = []
        start = time.monotonic()
        for step in range(3):
            e, _ = stream(
                c,
                {
                    "model": MODEL,
                    "analysis_id": task["analysis_id"],
                    "step": step,
                    "confirmed": True,
                },
            )
            if (
                e["finish"] != "stop"
                or time.monotonic() - start > 45
                or (step < 2 and time.monotonic() - start > 15)
            ):
                raise Stop("incomplete summary")
            events.append(e)
        return events


def totals(engine):
    with engine.connect() as c:
        log = c.execute(
            text(
                "select count(*),count(distinct request_id),coalesce(sum(total_tokens),0),count(*) filter (where status!='succeeded' or token_source is distinct from 'actual') from api_request_logs"
            )
        ).one()
        daily = c.execute(
            text(
                "select coalesce(sum(request_count),0),coalesce(sum(total_tokens),0) from usage_daily"
            )
        ).one()
        if log[0] != log[1] or log[3] or daily != (log[0], log[2]):
            raise Stop("settlement mismatch")
        return log[0], int(log[2])


async def run_one(gate, engine, keys, accounts, monitor, release):
    if type(gate) is not Performance or not gate.allowed_time():
        raise Stop("performance window closed")
    number = gate.next_number()
    if number > len(ROWS):
        raise Stop("matrix ended")
    group, tier, link, calls, _ = ROWS[number - 1]
    approval = Window(release)
    fields = json.loads(release.read_bytes())
    if fields.get("batch") != number or fields.get("attended") is not True:
        raise Stop("need current manual batch release")
    path = gate.folder / f"result-{number:02d}.jsonl"
    with path.open("x", encoding="utf8") as f:

        def record(item):
            if item.get("outcome") == "dispatch" and link == "direct":
                gate.debit("direct")
            f.write(json.dumps(item) + "\n")
            f.flush()

        def inspect():
            gate.guard()
            return monitor()

        task = Batch("ubuntu", link, group, tier, inspect, record)
        await asyncio.to_thread(monitor.drain)
        approval.verify(task)
        before = totals(engine)
        gate.open_batch(number)
        gate.ends = min(gate.ends, time.monotonic() + fields["end_utc"] - time.time())
        try:
            async with asyncio.timeout(180):
                if group in "ABCD":
                    result = await task.run(
                        () if link == "direct" else keys[:tier], window=approval
                    )
                    if result["sent"] != calls:
                        raise Stop("dispatch mismatch")
                else:
                    approval.claim(task)
                    if group == "E":

                        async def lane(i):
                            await asyncio.sleep(0.4 * i)
                            result = await asyncio.to_thread(
                                history, accounts[i], (gate.folder / "E61.pdf").read_bytes()
                            )
                            if not all(v["matched"] for v in result):
                                raise Stop("document mismatch")
                            record({"lane": i, "events": result})

                        async with asyncio.TaskGroup() as jobs:
                            for i in range(tier):
                                jobs.create_task(lane(i))
                        result = {"sent": calls}
                    else:
                        result = {
                            "events": await asyncio.to_thread(
                                web_single, gate.folder, accounts[0], group
                            )
                        }
                approval.verify(task)
                gate.close_batch(await asyncio.to_thread(monitor.drain))
                after = totals(engine)
                if after[0] - before[0] != (0 if link == "direct" else calls):
                    raise Stop("wrong request count")
                record(
                    {
                        "batch": number,
                        "result": result,
                        "tokens_delta": after[1] - before[1],
                        "used": gate.total,
                    }
                )
        except BaseException:
            gate.paused = True
            gate.drained = False
            raise
