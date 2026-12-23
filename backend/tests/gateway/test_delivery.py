from io import BytesIO

import pytest
from docx import Document

from app.gateway.protocol import Reject
from app.office.reduction import replace_section, split

from .test_office import keep, link, wait
from .test_office import office as office_fixture
from .test_planning import result, submit

office = office_fixture


def test_coverage_bounds():
    data = ["段落\n" * 2000, "乙" * 3601]
    batches = split(data)
    for i, d in enumerate(data):
        assert "".join(data[j][a:b] for j, a, b in batches if i == j) == d
    with pytest.raises(Reject):
        split(["文" * 25201])
    with pytest.raises(Reject):
        replace_section("甲甲", "将“甲”改为“乙”")


def test_reduction(office):
    c, cid, *_ = office
    b = BytesIO()
    doc = Document()
    for i in range(82):
        doc.add_paragraph(f"第{i}项：" + "设备维护前隔离电源并确认防护到位。" * 6)
    doc.add_paragraph("最后的安全须知")
    doc.save(b)
    file = wait(c, keep(c, cid, b.getvalue(), "long.docx"))["files"][0]
    for text in ["根据材料生成Word手册", "根据材料生成PPT"]:
        job = result(c, submit(c, cid, text, [file["id"]]))
        spans = job["receipts"][0]["coverage"]
        assert len(job["request_ids"]) == len(spans) + 1 >= 3
        assert spans[-1]["end"] > 8000
        phases = job["timeline"]
        assert [s for s in phases if "处理长材料" in s] == [
            f"处理长材料 · 第 {i}/{len(spans)} 批" for i in range(1, len(spans) + 1)
        ]
        assert phases[-1] == "校验并保存文件"
        assert any("整合" in s or "合并" in s for s in phases)
        assert c.get(link(job["files"][0])).status_code == 200
    edit = result(c, submit(c, cid, "将“最后的安全须知”改为“作业确认”", [file["id"]]))
    assert not edit["request_ids"]
    new = Document(BytesIO(c.get(link(edit["files"][0])).content))
    assert "作业确认" in new.paragraphs[-1].text
    assert c.get(link(file)).content == b.getvalue()
    assert "段落" not in new.paragraphs[-1].text
    conversion = result(c, submit(c, cid, "将Word转换为PDF", [file["id"]]))
    assert not conversion["request_ids"]
    assert c.get(link(conversion["files"][0])).content.startswith(b"%PDF")


def test_delete_delivery(office):
    from contextlib import closing

    from .test_access import login
    from .test_office import J

    c, cid, _, db, _ = office
    job = result(c, submit(c, cid, "生成一份安全培训Word"))
    v2 = result(c, submit(c, cid, "修改上一份Word，补充签到要求"))
    from urllib.parse import unquote

    first = job["files"][0]
    assert not first["name"].startswith("report-")
    assert v2["files"][0]["name"].endswith("_v2.docx")
    assert unquote(c.get(link(first)).headers["content-disposition"]).endswith(first["name"])
    url = J + "/" + job["id"]
    with closing(login(db, "admin")[0]) as other:
        assert other.get(url).status_code == 404
        assert other.get(link(first)).status_code == 404
        assert other.delete(url).status_code == 404
    assert c.delete(url).status_code == 409
    assert c.delete(J + "/" + v2["id"]).json() == {"removed": True, "cleanup_pending": False}
    assert c.get(link(v2["files"][0])).status_code == 404
    assert c.get(link(job["files"][0])).status_code == 200
    assert c.delete(url).status_code == 200
    assert c.get(link(job["files"][0])).status_code == 404


def test_newline_capacity():
    text = ("甲" * 3000 + "\n") * 8 + "尾" * 1192
    assert len(text) == 25200
    spans = split([text])
    assert len(spans) == 7
    assert "".join(text[a:b] for _, a, b in spans) == text


def test_full_deck_not_summary(office):
    from pptx import Presentation

    c, cid, *_ = office
    deck = Presentation()
    lines = []
    for i in range(11):
        line = f"材料{i}：" + "复核交接记录。" * 80
        deck.slides.add_slide(deck.slide_layouts[0]).shapes.title.text = line
        lines.append(line)
    buf = BytesIO()
    deck.save(buf)
    f = wait(c, keep(c, cid, buf.getvalue(), "whole.pptx"))["files"][0]
    job = result(c, submit(c, cid, "将PPT全文转换为Word", [f["id"]]))
    assert not job["request_ids"]
    doc = Document(BytesIO(c.get(link(job["files"][0])).content))
    assert len(doc.tables) == len(lines)
    assert [t.cell(1, 1).text for t in doc.tables] == lines


def test_word_enumeration_is_not_a_sheet_column():
    from app.office.routing import route

    prompt = "根据附件生成 Word 培训手册。分三段汇总入场、设备操作和离场的地点、颜色及凭证要求，不逐组列举。"
    assert route(prompt, True) == "generate"
    assert route("统计金额列并生成 Word 报告", True) == "compute"
    assert route("汇总成绩列生成 Word 报告", True) == "compute"


def test_safe_delivery_name():
    from app.office.delivery import filename

    assert filename("设备升级方案", "docx", 1) == "设备升级方案.docx"
    assert filename("设备升级方案_v2", "docx", 3) == "设备升级方案_v3.docx"
    assert len(filename("A"*300, "docx", 1234).encode()) <= 160
    assert filename("CON", "pdf", 1) == "办公报告.pdf"
    bad = filename("../敏感\\路径:\r\n\u202e附录%3F" + "字" * 200, "pptx", 2)
    assert bad.endswith("_v2.pptx") and len(bad.encode()) < 180
    assert not any(t in bad for t in ("..", "/", "\\", ":", "\r", "\n", "\u202e", "%"))
    with pytest.raises(ValueError):
        filename("异常", "exe", 1)
