import io
import json
import sys
import threading
import time
import zipfile
from contextlib import closing
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from app.core.model_config import load_model_config
from app.gateway.attachments import Store, worker
from app.gateway.extract import LIMIT, Invalid, extract
from app.gateway.protocol import Reject, prepare

from .support import BASE, BODY, CHAT
from .test_access import login
from .test_protocol import record


def package(**parts):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        for path, body in parts.items():
            z.writestr(path, body)
    return buf.getvalue()


def test_word_table_and_paragraph():
    doc = package(
        **{
            "word/document.xml": "<document><body><p><t>首段</t></p><tbl><tr><tc><t>日期</t></tc><tc><t>周五</t></tc></tr></tbl></body></document>"
        }
    )
    parts = extract("会议.docx", doc)["blocks"]
    assert parts[0][1] == "首段" and parts[1][1] == "日期\t周五" and "表格" in parts[1][0]


@pytest.mark.parametrize("ext", ["xlsx", "pptx"])
def test_office_order(ext):
    xl = ext == "xlsx"
    folder, base = ("xl", "workbook") if xl else ("ppt", "presentation")
    item = "sheet" if xl else "sldId"
    rels = "<Relationships><r Id='r1' Target='page.xml'/></Relationships>"
    doc = f"<{base} xmlns:r='test'><{item} r:id='r1' name='统计'/></{base}>"
    page = (
        "<worksheet><sheetData><row r='1'><c r='A1' t='inlineStr'><is><t>总量</t></is></c><c r='C1'><v>42</v></c></row></sheetData></worksheet>"
        if xl
        else "<sld><p><t>项目</t><t>状态</t></p></sld>"
    )
    raw = package(
        **{
            f"{folder}/{base}.xml": doc,
            f"{folder}/_rels/{base}.xml.rels": rels,
            f"{folder}/page.xml": page,
        }
    )
    label, value = extract("a." + ext, raw)["blocks"][0]
    if xl:
        assert "统计" in label and "总量\t\t42" in value
    else:
        assert "幻灯片 1" == label and value == "项目状态"


def screenshot(fmt="PNG"):
    img = Image.new("RGB", (720, 165), "white")
    if sys.platform == "win32":
        font = ImageFont.truetype("arial.ttf", 70)
        ImageDraw.Draw(img).text((50, 32), "TEST ERROR 502", fill="black", font=font)
    b = io.BytesIO()
    img.save(b, fmt)
    return b.getvalue()


def test_pdf_text():
    b = io.BytesIO()
    pdf = Canvas(b)
    for word in ("hello", "world"):
        pdf.drawString(80, 700, word)
        pdf.showPage()
    pdf.save()
    assert extract("2.pdf", b.getvalue())["blocks"] == [["第 1 页", "hello"], ["第 2 页", "world"]]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows OCR")
@pytest.mark.parametrize("ext", ["png", "jpeg", "jpg", "webp", "pdf"])
def test_screenshot_worker(ext):
    raw = screenshot("JPEG" if ext in {"jpg", "jpeg"} else "WEBP" if ext == "webp" else "PNG")
    if ext == "pdf":
        b = io.BytesIO()
        pdf = Canvas(b)
        pdf.drawImage(ImageReader(io.BytesIO(raw)), 50, 650, width=480, height=110)
        pdf.save()
        raw = b.getvalue()
    result = worker("test." + ext, raw, threading.Event())
    label, val = result["blocks"][0]
    assert "OCR" in label and "502" in val.replace(" ", "") and result["notes"]


@pytest.mark.parametrize(
    "filename,data",
    [
        ("../x.txt", b"123"),
        ("x.jpg", b"test"),
        ("test.pdf", b"invalid"),
        ("x.txt", b"PK\x03\x04hi"),
        ("x.doc", b"text"),
        ("x.json", b"{"),
        ("x.txt", b"a" * (LIMIT["file_bytes"] + 1)),
        ("x.docx", package(**{"../test": "x"})),
        ("x.docx", package(**{"word/vbaProject.bin": "123"})),
        ("x.docx", package(**{"word/document.xml": "x" * 100000})),
        ("x.txt", b"a" * (LIMIT["text_chars"] + 1)),
    ],
    ids=[str(i) for i in range(11)],
)
def test_content_rejected(filename, data):
    with pytest.raises((Invalid, ValueError, OSError)):
        extract(filename, data)


def test_selection_expiry_and_cancel():
    s = Store()
    key, v = s.add((1, 2), "a.txt", 24)
    v.update(extract("a.md", "# 甲\n原文一\n# 乙\n原文二".encode()))
    body = BODY | {"attachments": [{"id": key, "parts": [1]}]}
    with pytest.raises(Reject):
        s.expand((1, 3), body)
    assembled = s.expand((1, 2), body)["messages"]
    assert "原文一" not in str(assembled) and "原文二" in str(assembled)
    assert assembled[0]["role"] == "system" and assembled[-1]["content"].endswith("ab")
    v["until"] = 0
    with pytest.raises(Reject):
        s.find((1, 2), key)
    assert v["cancel"].is_set() and not s.items
    with pytest.raises(Invalid, match="取消"):
        worker("a.txt", b"ok", v["cancel"])


@pytest.mark.parametrize(
    "name,data,expected",
    [
        ("a.txt", "文本".encode("utf16"), "文本"),
        ("a.csv", "月份,累计\n1,35".encode("gb18030"), "月份\t累计"),
        ("a.json", b'{"a":5}', "5"),
    ],
)
def test_encoding(name, data, expected):
    assert expected in extract(name, data)["blocks"][0][1]


def test_max_and_boundary():
    spec = load_model_config().models[0]
    caps = {"max_input_bytes": 65536, "max_output_tokens": spec.max_context_tokens}
    plan, hold, _ = prepare(spec, BODY, caps, "playground", True)
    assert plan["max_tokens"] == 16380 and hold == 16384
    data = BODY | {"messages": [{"role": "user", "content": "Z" * 16380}]}
    assert prepare(spec, data, caps, "playground", True)[0]["max_tokens"] == 1
    with pytest.raises(Reject, match="context_limit"):
        prepare(spec, data | {"max_tokens": 2}, caps, "playground", True)
    data["messages"].append({"role": "user", "content": "Z"})
    with pytest.raises(Reject, match="context_limit"):
        prepare(spec, data, caps, "playground", True)


def test_local_vision_template_and_usage(monkeypatch):
    spec = load_model_config().models[0]
    v = SimpleNamespace(**{k: getattr(spec, k) for k in type(spec).model_fields})
    v.native_vision = True
    v.tokenizer = SimpleNamespace(implementation="vllm_tokenize")
    caps = {"max_input_bytes": 65536, "max_output_tokens": 16384}
    s = Store()
    k, f = s.add((1, 2), "a.jpg", 1000)
    f.update(extract("a.jpg", screenshot("JPEG"), True))
    body = s.expand((1, 2), BODY | {"attachments": [{"id": k}]})
    sent = []

    def count(client, url, json):
        sent.append(json)
        return httpx.Response(200, json={"count": 322, "max_model_len": 16384})

    monkeypatch.setattr(httpx.Client, "post", count)
    req, hold, meter = prepare(v, body, caps, "playground", False)
    assert req["max_tokens"] == 16062 and hold == 16384
    assert sent[0]["messages"] == req["messages"] and sent[0]["add_generation_prompt"]
    assert req["messages"][-1]["content"][0]["image_url"]["url"].startswith("data:image/")
    assert meter.values(False)["total_tokens"] is None
    with pytest.raises(Reject):
        prepare(v, json.loads(json.dumps(body)), caps, "playground", False)
    monkeypatch.setattr(httpx.Client, "post", lambda *a, **kw: httpx.Response(503))
    with pytest.raises(Reject, match="tokenizer_unavailable"):
        prepare(v, body, caps, "playground", False)


ROOT = BASE + "/api/v1/playground/"


def put(c, text, name="info.txt"):
    return c.post(
        ROOT + "files",
        headers={"Content-Type": "text/plain", "X-File-Name": name},
        content=text,
        timeout=12,
    )


def test_upload_permissions_usage_cleanup(inference, lab):
    c, db, _, _, h = inference
    _, rt = lab
    user, *_ = login(db, "employee")
    other, *_ = login(db, "admin")
    with closing(user), closing(other):
        assert put(c, b"No").status_code in (401, 403)
        assert put(user, b"No", "image.jpg").status_code == 415
        result = put(user, b"invoice 20")
        assert result.status_code == 200, result.text
        k = result.json()["id"]
        k2 = put(user, b"invoice 25").json()["id"]
        assert "invoice" not in result.text
        link = ROOT + "files/" + k
        assert user.post(link + "/match", json={"keywords": "invoice"}).json() == {"parts": [0]}
        assert other.delete(link).status_code == 404
        body = BODY | {"attachments": [{"id": k}, {"id": k2}], "stream": False}
        assert other.post(ROOT + "context", json=body).status_code == 404
        assert other.post(ROOT + "chat/completions", json=body).status_code == 404
        assert c.post(CHAT, json=body, headers=h).status_code == 403
        for _ in range(2):
            snap = user.post(ROOT + "context", json=body).json()
            reply = user.post(ROOT + "chat/completions", json=body)
            assert reply.status_code == 200, reply.text[:120]
            row = record(db, reply)
            assert (
                row.input_tokens == snap["prompt_tokens"] == reply.json()["usage"]["prompt_tokens"]
            )
            assert row.total_tokens == reply.json()["usage"]["total_tokens"]
            body["messages"] = body["messages"] + [
                {"role": "assistant", "content": "ok"},
                {"role": "user", "content": "next"},
            ]
        assert user.delete(link).status_code == 200 and k not in rt.files.items
        assert user.post("auth/logout", json={}).is_success
        for _ in range(35):
            if k2 not in rt.files.items:
                break
            time.sleep(0.1)
        assert k2 not in rt.files.items


def test_long_streaming_output_and_cap():
    from app.gateway.protocol import Events

    spec = load_model_config().models[0]
    caps = {"max_input_bytes": 4096, "max_output_tokens": 8200}
    body, _, meter = prepare(spec, BODY, caps, "playground", True)
    assert body["max_tokens"] == 8200
    parser = Events(meter)
    event = b'data: {"choices":[{"delta":{"content":"' + b"Z" * 100 + b'"}}]}\n\n'
    for i in range(82):
        assert list(parser.feed(event, i)) == [event]
    list(
        parser.feed(
            b'data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n\ndata: [DONE]\n\n', 91
        )
    )
    assert meter.done and meter.values(True)["output_tokens"] == 8200


def test_limits_and_long_document_selection():
    store = Store()
    key, item = store.add((3, 4), "x.md", 18012)
    item.update(extract("x.md", b"# A\n" + b"w" * 18000 + b"\n# B\nOK"))
    for _ in range(LIMIT["count"] - 1):
        store.add((3, 4), "x.txt", 1)
    with pytest.raises(Reject, match="attachment_limit"):
        store.add((3, 4), "x.txt", 1)
    args = {"max_input_bytes": 65536, "max_output_tokens": 4096}
    spec = load_model_config().models[0]
    ref = {"id": key}

    def plan():
        return prepare(
            spec, store.expand((3, 4), BODY | {"attachments": [ref]}), args, "playground", True
        )

    with pytest.raises(Reject, match="context_limit"):
        plan()
    ref["parts"] = [len(item["blocks"]) - 1]
    assert "OK" in str(plan()[0])
    args["max_input_bytes"] = 20
    with pytest.raises(Reject, match="input_too_large"):
        plan()


def test_disconnect_releases_file_slot(monkeypatch):
    import asyncio
    from typing import ClassVar

    from starlette.requests import ClientDisconnect

    from app.gateway import attachments

    store = Store()
    rt = SimpleNamespace(files=store, by_path={CHAT: SimpleNamespace()})

    class Upload:
        app = SimpleNamespace(state=SimpleNamespace(gateway=rt))
        headers: ClassVar = {
            "content-type": "text/plain",
            "x-file-name": "a.txt",
            "content-length": "8",
        }
        method = "POST"
        url = SimpleNamespace(path="/api/v1/playground/files")
        path_params: ClassVar = {}
        query_params: ClassVar = {}

        async def stream(self):
            yield b"123"
            raise ClientDisconnect()

    monkeypatch.setattr(attachments, "auth", lambda req: ((1, 2), {}))
    assert asyncio.run(attachments.files(Upload())).status_code == 408
    assert not store.items
