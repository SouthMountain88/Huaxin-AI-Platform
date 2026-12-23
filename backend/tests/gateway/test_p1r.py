import asyncio
import threading

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ApiRequestLog as Log
from app.db.models import UsageDaily
from app.gateway import ledger
from app.gateway.decode import DecodeQueue
from app.gateway.protocol import Reject

from .support import BODY, CHAT
from .test_recovery import pending


def test_five_including_corrupt():
    async def run():
        q = DecodeQueue()

        def worker(i):
            import time

            time.sleep(0.04)
            if i == 2:
                raise Reject(400, "invalid_image")
            return i

        results = await asyncio.gather(
            *(q.run(100, lambda i=i: worker(i), threading.Event()) for i in range(5)),
            return_exceptions=True,
        )
        assert results[:2] == [0, 1] and results[3:] == [3, 4]
        assert results[2].code == "invalid_image" and q.count == q.size == 0

    asyncio.run(run())


@pytest.mark.parametrize("case", ["count", "bytes", "timeout", "queue_cancel", "running_cancel"])
def test_queue(case):
    async def run():
        q = DecodeQueue(1, 1, 100, 0.15 if case == "timeout" else 2)
        entered = threading.Event()
        done = threading.Event()
        cancel = threading.Event()
        calls = []

        def work():
            entered.set()
            done.wait(4)

        task = asyncio.create_task(q.run(80, work, cancel))
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            if case == "bytes":
                with pytest.raises(Reject, match="image_queue_bytes"):
                    await q.run(101, lambda: None, threading.Event())
            nxt = asyncio.create_task(q.run(80, lambda: calls.append(1), threading.Event()))
            await asyncio.sleep(0.01)
            assert (q.count, q.size) == (1, 80)
            if case == "count":
                with pytest.raises(Reject, match="image_queue_full"):
                    await q.run(1, lambda: None, threading.Event())
            if case == "timeout":
                with pytest.raises(Reject, match="image_queue_timeout"):
                    await nxt
            elif case == "queue_cancel":
                nxt.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await nxt
            elif case == "running_cancel":
                task.cancel()
                await asyncio.sleep(0.03)
                assert cancel.is_set() and not calls and q.sem.locked()
            assert not calls
        finally:
            done.set()
            await asyncio.gather(task, nxt, return_exceptions=True)
        assert q.count == q.size == 0 and not q.sem.locked()
        assert calls == ([] if case in ("timeout", "queue_cancel") else [1])

    asyncio.run(run())


def test_cancel_unknown_once(inference):
    _, db, u, k, _ = inference
    from app.control.shared import now
    from app.gateway.meter import Meter

    rid = pending(db, u, k, now())
    m = Meter("llm", mock_counting=False)
    m.usage({"prompt_tokens": 73})
    values = m.values(False) | {
        "status": "disconnected",
        "finished_at": now(),
        "error_type": "client_disconnected",
    }
    assert ledger.finish(db, rid, values)
    assert not ledger.finish(db, rid, values)
    with Session(db) as s:
        row = s.scalar(select(Log).where(Log.request_id == rid))
        assert row.input_tokens == 73 and row.total_tokens is None and row.token_source == "unknown"
        assert row.reserved_tokens is None
        assert s.scalar(select(UsageDaily.request_count).where(UsageDaily.user_id == u)) == 1


def test_text_bypasses_decode(inference, lab, monkeypatch):
    c, _, _, _, h = inference

    async def forbidden(*args):
        pytest.fail("text queued")

    monkeypatch.setattr(lab[1].decode, "run", forbidden)
    assert c.post(CHAT, headers=h, json=BODY).status_code == 200


@pytest.mark.parametrize("stage", ["queued", "running", "corrupt"])
def test_http_image_terminal(inference, stage, monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4

    from starlette.requests import Request

    from app.gateway import attachments, decode
    from app.gateway.main import disconnected
    from phase5.workbench import directory

    from .test_multimodal import data_url, png

    _, db, _, _, headers = inference
    spec = directory(True, True).models[0]
    rid = uuid4()
    loop_queue = DecodeQueue(1)
    rt = SimpleNamespace(engine=db, decode=loop_queue)
    started = threading.Event()

    def worker(name, raw, cancel, native):
        started.set()
        assert cancel.wait(4)
        raise attachments.Invalid("cancelled")

    if stage != "corrupt":
        monkeypatch.setattr(attachments, "worker", worker)

    async def run():
        q = asyncio.Queue()
        req = Request(
            {"type": "http", "headers": [(b"authorization", headers["Authorization"].encode())]},
            q.get,
        )
        req.state.request_id = rid
        req.state.body_size = 512
        data = BODY | {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": data_url(b"bad" if stage == "corrupt" else png())},
                        }
                    ],
                }
            ]
        }
        if stage == "queued":
            await loop_queue.sem.acquire()
        task = asyncio.create_task(
            decode.checked(rt, req, "api_key", spec, data, None, disconnected)
        )
        if stage != "corrupt":
            async with asyncio.timeout(3):
                while not (loop_queue.count or started.is_set()):
                    await asyncio.sleep(0.01)
            await q.put({"type": "http.disconnect"})
        with pytest.raises(
            Reject, match="invalid_image" if stage == "corrupt" else "client_disconnected"
        ):
            await task
        if stage == "queued":
            loop_queue.sem.release()
            assert not started.is_set()
        assert not loop_queue.sem.locked() and loop_queue.size == 0

    asyncio.run(run())
    with Session(db) as s:
        row = s.scalars(select(Log).where(Log.request_id == rid)).one()
        assert row.status == "rejected" and row.status_code == (400 if stage == "corrupt" else 499)
        assert row.reserved_tokens is None and row.total_tokens is None


def test_batch_corrupt_middle(monkeypatch):
    import httpx

    from .test_multimodal import data_url, png, request

    monkeypatch.setattr(httpx.Client, "post", lambda *a, **k: pytest.fail("upstream"))
    url = data_url(png())
    with pytest.raises(Reject, match="invalid_image"):
        request([url, data_url(b"invalid"), url], count=3)
