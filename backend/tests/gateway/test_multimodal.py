import base64
import io
from contextlib import closing

import httpx
import pytest
from PIL import Image

from app.gateway.protocol import Reject, prepare
from phase5.workbench import directory

from .support import BODY
from .test_access import login
from .test_attachments import ROOT
from .test_conversations import api, ask, send


def png():
    buf = io.BytesIO()
    Image.new("RGB", (128, 128), "blue").save(buf, "PNG")
    return buf.getvalue()


def data_url(raw):
    return "data:image/png;base64," + base64.b64encode(raw).decode()


def request(urls, text="颜色？", count=1):
    spec = directory(True, True).models[0]
    spec.image_count = count
    parts = [{"type": "text", "text": text}] + [
        {"type": "image_url", "image_url": {"url": u}} for u in urls
    ]
    return prepare(
        spec,
        BODY | {"messages": [{"role": "user", "content": parts}]},
        {"max_input_bytes": 65536, "max_output_tokens": 16384},
        "api_key",
        False,
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "https://example.invalid/a.png",
        "file:///private",
        "data:image/png;base64,!!",
        data_url(b"not PNG"),
        data_url(png()).replace("png", "jpeg"),
        data_url(b"z" * 680001),
    ],
)
def test_reject_untrusted(url, monkeypatch):
    monkeypatch.setattr(httpx.Client, "post", lambda *a, **kw: pytest.fail("outbound"))
    with pytest.raises(Reject):
        request([url])


def test_multiple_and_context(monkeypatch):
    url = data_url(png())
    monkeypatch.setattr(
        httpx.Client,
        "post",
        lambda *a, **kw: httpx.Response(200, json={"count": 16000, "max_model_len": 16384}),
    )
    with pytest.raises(Reject, match="image_count"):
        request([url, url])
    body, reserved, meter = request([url, url], count=2)
    assert len(body["messages"][0]["content"]) == 3
    assert body["max_tokens"] <= 384 and reserved == 16000 + body["max_tokens"]
    assert meter.values(False)["total_tokens"] is None
    with pytest.raises(Reject, match="input_too_large"):
        request([url], "你" * 22000)


def test_image_transport_separate(monkeypatch):
    buf = io.BytesIO()
    Image.effect_noise((512, 512), 80).save(buf, "PNG")
    assert len(buf.getvalue()) > 65536
    monkeypatch.setattr(
        httpx.Client,
        "post",
        lambda *a, **kw: httpx.Response(200, json={"count": 500, "max_model_len": 16384}),
    )
    body, _, _ = request([data_url(buf.getvalue())])
    assert body["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/")


def test_private_preview(inference, monkeypatch):
    _, db, *_ = inference
    # Synthetic parser output, exercises persistence independent of OS OCR.
    from app.gateway import attachments, extract

    def fixture(*args):
        return {
            "blocks": [["截图", "合成测试"]],
            "notes": ["OCR"],
            "preview": extract.picture(png(), "png", True)["image"],
        }

    monkeypatch.setattr(attachments, "worker", fixture)
    c, *_ = login(db, "employee")
    other, *_ = login(db, "employee")
    with closing(c), closing(other):
        up = c.post(
            ROOT + "files",
            headers={"X-File-Name": "a.png", "Content-Type": "image/png"},
            content=png(),
        ).json()
        r = send(c, ask() | {"attachments": [{"id": up["id"]}]})
        cid = r.headers["x-conversation-id"]
        fid = r.headers["x-bound-files"]
        args = {"id": cid, "file": fid}
        assert api(c, "preview", **args).json()["image"].startswith("data:image/png")
        assert api(other, "preview", **args).status_code == 404
        assert send(c, ask("继续", cid) | {"attachments": [{"id": fid}]}).is_success
        assert api(c, "delete", id=cid).is_success
        assert api(c, "preview", **args).status_code == 404


def test_two_scanned_pages_select_one(monkeypatch):
    from app.gateway.attachments import Store
    from app.gateway.documents import plan

    spec = directory(True, True).models[0]
    owner = (1, 2)
    store = Store()
    key, item = store.add(owner, "scan.pdf", 500)
    item.update(
        blocks=[["第 1 页 · OCR", "first"], ["第 2 页 · OCR", "second"]],
        notes=[],
        scans={"1": data_url(png()), "2": data_url(png())},
    )
    caps = {"max_input_bytes": 65536, "max_output_tokens": 16384}

    def resolve(question):
        body = BODY | {
            "messages": [{"role": "user", "content": question}],
            "attachments": [{"id": key}],
        }
        return plan(store, owner, body, spec, caps).next_payload()["messages"][-1]["content"]

    monkeypatch.setattr(
        httpx.Client,
        "post",
        lambda *a, **kw: httpx.Response(200, json={"count": 500, "max_model_len": 16384}),
    )
    assert isinstance(resolve("文字是什么"), str)
    with pytest.raises(Reject, match="select_scan_page"):
        resolve("分析图表")
    blocks = resolve("第2页有什么图表")
    assert len(blocks) == 2 and blocks[0]["type"] == "image_url"
    assert "second" in blocks[1]["text"] and "first" not in blocks[1]["text"]
