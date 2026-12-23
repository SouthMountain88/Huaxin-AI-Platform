import hashlib
import io
import json
import os
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from docx import Document
from PIL import Image, ImageDraw, ImageFont
from reportlab.pdfgen.canvas import Canvas

from app.gateway.mock import controls
from app.office.documents import CoverageError, evidence
from app.office.rendering import pdf

from .test_office import keep, link, wait
from .test_office import office as office_fixture
from .test_planning import result, submit

office = office_fixture
SAMPLES = Path(__file__).resolve().parents[3] / ".local" / "office73-samples"


def download(c, job, i, name):
    file = job["files"][i]
    response = c.get(link(file))
    assert response.status_code == 200
    raw = response.content
    assert hashlib.sha256(raw).hexdigest() == file["sha256"]
    SAMPLES.mkdir(exist_ok=True, parents=True)
    (SAMPLES / name).write_bytes(raw)
    return raw


def test_handbook(office, monkeypatch):
    c, cid, *_ = office
    raw = Path(__file__).with_name("shift.pptx").read_bytes()
    f = wait(c, keep(c, cid, raw, "shift.pptx"))["files"][0]
    body = [
        "一、开始交接",
        "接班人对照交接记录核实设备编号，再检查防护罩和急停标识。发现异常时，先停止操作。",
        "二、报告异常",
        "• 通知班组长，说明发现时间和设备编号。",
        "• 描述观察到的现象，记录尚未完成的事项。",
        "三、双方确认",
        "接班人复述未完成事项，双方确认无误后签名并填写交接日期。",
    ]
    monkeypatch.setattr(
        controls,
        "office_reply",
        json.dumps({"title": "设备交接班培训手册", "paragraphs": body}, ensure_ascii=False),
    )
    job = result(c, submit(c, cid, "将 PPT 整理为 Word 培训手册", [f["id"]]))
    assert len(job["request_ids"]) == 1
    doc = Document(io.BytesIO(download(c, job, 0, "handbook.docx")))
    assert len(doc.tables) == 3 and "班组长" in doc.tables[1].cell(2, 1).text
    assert [p.style.name for p in doc.paragraphs].count("List Bullet") == 2
    assert "幻灯片 3" in doc.paragraphs[-1].text
    assert c.get(link(f)).content == raw


def test_chinese_pair(office, monkeypatch):
    c, cid, *_ = office
    body = [
        "一、提交问题",
        "写明设备编号、异常出现时间和可复现的操作步骤。不要把账号密码或业务数据粘贴到工单中。",
        "二、跟进处理",
        "• 记录工单编号和负责人的联系方式。",
        "• 若现象发生变化，在原工单补充说明。",
        "三、确认结果",
        "按最初的操作步骤重新验证。问题仍存在时记录实际结果，请负责人继续处理。",
    ]
    monkeypatch.setattr(
        controls,
        "office_reply",
        json.dumps({"title": "设备报修操作指南", "paragraphs": body}, ensure_ascii=False),
    )
    job = result(c, submit(c, cid, "生成设备报修操作指南 Word 和 PDF"))
    word = Document(io.BytesIO(download(c, job, 0, "guide.docx")))
    assert word.paragraphs[1].style.name == "Heading 1"
    assert "PAGE" in word.sections[0].footer._element.xml
    raw = download(c, job, 1, "guide.pdf")
    with pdfium.PdfDocument(raw) as book:
        assert len(book) == 1 and "确认结果" in book[0].get_textpage().get_text_bounded()


def scan():
    from reportlab.lib.utils import ImageReader

    img = Image.new("RGB", (1180, 420), "white")
    g = ImageDraw.Draw(img)
    path = Path(os.getenv("SYSTEMROOT", "C:/Windows")) / "Fonts/msyh.ttc"
    font = ImageFont.truetype(
        str(path if path.exists() else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"), 52
    )
    g.text((55, 75), "交接登记   SHIFT  2026", font=font, fill="black")
    g.text((55, 190), "双方签名并填写交接日期", font=font, fill="black")
    buf = io.BytesIO()
    page = Canvas(buf, pagesize=(590, 210))
    page.drawImage(ImageReader(img), 0, 0, 590, 210)
    page.save()
    return buf.getvalue()


@pytest.mark.parametrize("image", [True, False])
def test_pdf_word(office, tmp_path, image):
    c, cid, *_ = office
    if image:
        raw = scan()
    else:
        p = tmp_path / "input.pdf"
        pdf(
            p,
            "交接记录",
            ["设备编号     操作人     复核日期", "HX-08          王明        2026-12-21"],
        )
        raw = p.read_bytes()
    f = wait(c, keep(c, cid, raw, "shift.pdf"))["files"][0]
    original = c.get(link(f))
    assert original.status_code == 200 and original.content == raw
    SAMPLES.mkdir(exist_ok=True, parents=True)
    (SAMPLES / ("scan-input.pdf" if image else "text-input.pdf")).write_bytes(original.content)
    assert submit(c, cid, "将 PDF 原样转为 Word", [f["id"]]).json()["route"] == "clarify"
    before = controls.calls
    job = result(c, submit(c, cid, "将 PDF 转为 Word", [f["id"]]))
    assert not job["request_ids"] and before == controls.calls
    doc = Document(io.BytesIO(download(c, job, 0, "scan.docx" if image else "text.docx")))
    text = "".join("".join(p.text for p in doc.paragraphs).split())
    assert len(doc.inline_shapes) == 1 and "第1页" in text
    if image:
        assert "OCR" in text and "签名" in text and "2026" in text
    else:
        assert "HX-08" in text and "王明" in text


def test_missing_and_uncertain(tmp_path):
    page = Canvas(str(tmp_path / "s0"))
    page.drawString(32, 88, "one")
    page.showPage()
    page.drawString(32, 88, "two")
    page.save()
    with pytest.raises(CoverageError, match="missing_source_page"):
        evidence(tmp_path, 0, {"name": "test.pdf"}, [("第 1 页", "only first")])
    with pytest.raises(CoverageError, match="ocr_review_required"):
        evidence(tmp_path, 0, {"name": "test.pdf"}, [("第 1 页 · OCR", "？")])


def test_paginated_roundtrip(tmp_path):
    from types import SimpleNamespace

    from app.office import rendering

    data = {
        "title": "交接检查记录",
        "paragraphs": [f"记录{i}。" + "检查资料，确认日期。" * 20 for i in range(10)],
    }
    rendering.write(tmp_path / "draft.json", data)
    ctx = SimpleNamespace(stage=tmp_path / "stage", params={"step": "pdf"})
    rendering.execute(ctx)
    rendering.verify(ctx)
    with pdfium.PdfDocument(tmp_path / "out.pdf") as book:
        assert len(book) > 1
        for i in range(len(book)):
            assert f"第 {i + 1} 页" in book[i].get_textpage().get_text_bounded()
    data["title"] = "错误文本"
    (tmp_path / "draft.json").write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(ValueError):
        rendering.verify(ctx)


def test_parsed_only_disclosure(tmp_path):
    rows = evidence(tmp_path, 0, {"name": "材料.pdf", "blocks": []}, [("第 1 页", "节选")])
    assert "无法核对" in rows[0][1] and rows[0][2] is None


def test_page_fragment_order(tmp_path):
    page = Canvas(str(tmp_path / "s0"))
    page.drawString(32, 88, "one")
    page.showPage()
    page.drawString(32, 88, "two")
    page.save()
    rows = evidence(
        tmp_path,
        0,
        {"name": "test.pdf"},
        [
            ("第 1 页 · 片段 1", "第一页上半"),
            ("第 1 页 · 片段 2", "下半"),
            ("第 2 页 · OCR", "第二页扫描内容需要复核"),
        ],
    )
    assert [r[1] for r in rows] == ["第一页上半下半", "第二页扫描内容需要复核"]
    assert "OCR" in rows[1][0] and rows[1][2] == [0, 2]
