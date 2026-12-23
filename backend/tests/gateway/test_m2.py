import io

import httpx
import pytest
from PIL import Image

from app.gateway.attachments import Store
from app.gateway.documents import plan
from app.gateway.extract import extract
from app.gateway.protocol import Reject
from phase5.workbench import directory

from .support import BODY


def fixture(n, monkeypatch, limit=5, identical=False):
    owner = (4, 7)
    store = Store()
    spec = directory(True, True).models[0]
    spec.image_count = limit
    spec.max_body_bytes = 1179648 * limit
    refs = []
    for i in range(n):
        buf = io.BytesIO()
        Image.new("RGB", (1300, 800), (50 if identical else 20 * i, 100, 200)).save(buf, "PNG")
        k, item = store.add(owner, f"{i}.png", len(buf.getvalue()))
        item.update(extract(f"{i}.png", buf.getvalue(), True))
        refs.append({"id": k})

    def run(items, question="说明颜色"):
        return plan(
            store,
            owner,
            BODY | {"attachments": items, "messages": [{"role": "user", "content": question}]},
            spec,
            {"max_input_bytes": 65536, "max_output_tokens": 16384},
        )

    monkeypatch.setattr(
        httpx.Client,
        "post",
        lambda *a, **kw: httpx.Response(200, json={"count": 3840, "max_model_len": 16384}),
    )
    return refs, run


@pytest.mark.parametrize("n", [1, 2, 3, 5])
def test_set(n, monkeypatch):
    refs, run = fixture(n, monkeypatch)
    task = run(refs)
    assert len(task.next_payload()["messages"][-1]["content"]) == n + 1
    assert task.calls == 1 and task.stages[0].snapshot["prompt_tokens"] == 3840


def test_history_does_not_spend_new_slot(monkeypatch):
    refs, run = fixture(2, monkeypatch, 1)
    for r in refs:
        assert run([r]).calls == 1
    with pytest.raises(Reject, match="image_count"):
        run(refs)


def test_same_picture_different_handles(monkeypatch):
    refs, run = fixture(2, monkeypatch, 1, True)
    assert len(run(refs).next_payload()["messages"][-1]["content"]) == 2


def test_shrink_only_this_round(monkeypatch):
    refs, run = fixture(3, monkeypatch)
    calls = []

    def count(*args, **kw):
        imgs = kw["json"]["messages"][-1]["content"][:-1]
        assert len(imgs) == 3
        calls.append(imgs[0]["image_url"]["url"])
        return httpx.Response(
            200, json={"count": 16400 if len(calls) == 1 else 12000, "max_model_len": 16384}
        )

    monkeypatch.setattr(httpx.Client, "post", count)
    assert "缩至" in str(run(refs).coverage)
    assert calls[0] != calls[1]
    run(refs)
    assert calls[2] == calls[0]


def test_fail_closed(monkeypatch):
    refs, run = fixture(5, monkeypatch)
    monkeypatch.setattr(
        httpx.Client,
        "post",
        lambda *a, **kw: httpx.Response(200, json={"count": 16600, "max_model_len": 16384}),
    )
    with pytest.raises(Reject, match="vision_context"):
        run(refs)
