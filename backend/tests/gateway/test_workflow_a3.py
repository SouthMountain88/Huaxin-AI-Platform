from io import BytesIO

from docx import Document
from pptx import Presentation

from .test_office import link
from .test_office import office as office_fixture
from .test_planning import result, submit

office = office_fixture


def test_long_training_deck_and_corresponding_speech(office):
    from .test_office import keep, wait

    c, cid, *_ = office
    source = Document()
    chapters = ["入场登记与安全帽", "设备检查与操作授权", "火警疏散与集合", "离场登记与复核"]
    for i in range(60):
        source.add_paragraph(
            f"第{i + 1}节 {chapters[i // 15]}。本次安全培训面向新员工。"
            "入场时应佩戴安全帽并登记，未经授权不得操作设备。发现异常时立即上报负责人。"
            "火警发生时走疏散通道，在集合点清点人数。离场须登记并核对工具。"
        )
    assert sum(len(p.text) for p in source.paragraphs) == 5616
    buf = BytesIO()
    source.save(buf)
    original = wait(c, keep(c, cid, buf.getvalue(), "handbook.docx"))["files"][0]
    job = result(c, submit(c, cid, "根据手册制作一份4页培训PPT，同时给一份参考讲稿", [original["id"]]))
    assert len(job["request_ids"]) == 3
    deck, speech = job["files"]
    slides = Presentation(BytesIO(c.get(link(deck)).content)).slides
    paragraphs = Document(BytesIO(c.get(link(speech)).content)).paragraphs
    titles = [next(s.text for s in page.shapes if s.name == "title") for page in slides]
    assert len(titles) == 4
    assert [p.text for p in paragraphs if p.text.startswith("第") and "页  " in p.text] == [
        f"第{i}页  {title}" for i, title in enumerate(titles, 1)
    ]


def test_dual(office):
    c, cid, *_ = office
    job = result(c, submit(c, cid, "制作一份4页培训ppt，同时给一份参考讲稿", []))
    p, d = job["files"]
    pres = Presentation(BytesIO(c.get(link(p)).content))
    text = "\n".join(x.text for x in Document(BytesIO(c.get(link(d)).content)).paragraphs)
    assert len(pres.slides) == 4
    for i, s in enumerate(pres.slides, 1):
        title = next(x.text for x in s.shapes if x.name == "title")
        assert f"第{i}页  {title}" in text
    again = result(c, submit(c, cid, "再给我一份对应讲稿", []))
    assert not again["request_ids"] and again["plan"]["inputs"][0]["id"] == p["id"]


def test_answer(office):
    from .test_conversations import api, ask, send
    from .test_office import chat

    c, cid, uid, db, _ = office
    response = send(c, ask("你可以做ppt吗", cid))
    assert response.is_success, response.text
    msg = api(c, "open", id=cid).json()["messages"][-1]
    for q in ["以word形式发我", "给我一个PDF版本", "上面的分析生成Excel"]:
        j = result(c, submit(c, cid, q))
        assert not j["request_ids"]
        f = j["files"][0]
        raw = c.get(link(f)).content
        if q.startswith("以"):
            assert msg["body"] in "\n".join(p.text for p in Document(BytesIO(raw)).paragraphs)
            other = chat(db, uid)
            assert submit(c, other, q, [j["plan"]["inputs"][0]["id"]]).status_code == 404
        if "Excel" in q:
            from openpyxl import load_workbook

            assert (
                load_workbook(BytesIO(raw)).active.cell(1, 1).value == msg["body"].splitlines()[0]
            )


def test_consultation(office):
    from uuid import uuid4

    from .test_conversations import api

    c, cid, _, _db, _ = office
    body = {"id": cid, "text": "你可以做ppt吗", "submission": str(uuid4()), "selected": False}
    for _ in range(2):
        info = api(c, "office", **body)
        assert info.json() == {"id": str(cid), "route": "capability"}, info.text
    history = api(c, "open", id=cid).json()["messages"]
    assert len(history) == 2 and "PPTX" in history[-1]["body"]
    d = result(c, submit(c, cid, "以word形式发我"))
    assert not d["request_ids"]
    assert (
        history[-1]["body"]
        == Document(BytesIO(c.get(link(d["files"][0])).content)).paragraphs[1].text
    )


def test_attachment_answer_then_multiple_formats(office, monkeypatch):
    import json

    from app.gateway.mock import controls

    from .test_attachments import put
    from .test_conversations import api, ask, send

    c, cid, *_ = office
    f = put(c, "员工手册：请假前先提交申请，审批通过后安排交接。".encode()).json()
    assert send(c, ask("请归纳请假制度", cid) | {"attachments": [{"id": f["id"]}]}).is_success
    msg = api(c, "open", id=cid).json()["messages"][-1]
    from uuid import UUID

    from sqlalchemy import select

    from app.db.models import ConversationMessage

    with office[3].connect() as conn:
        mid = conn.scalar(
            select(ConversationMessage.id).filter_by(
                conversation_id=UUID(str(cid)), role="assistant", status="completed"
            )
        )
    assert mid
    original = "answer:" + str(mid)
    for q, ext in [
        ("以Word形式发我", "docx"),
        ("整理为ppt形式给我", "pptx"),
        ("把上面的内容做成表格", "xlsx"),
        ("给我一个PDF版本", "pdf"),
        ("做成5页PPT", "pptx"),
    ]:
        if "5页" in q:
            plan = {
                "title": "制度解读",
                "style": "培训",
                "audience": "员工",
                "pages": [
                    {
                        "title": v,
                        "kind": "summary" if i == 3 else "point",
                        "points": ["请假制度"],
                        "sources": [1],
                    }
                    for i, v in enumerate(["概览", "申请", "审批", "交接"])
                ],
            }
            monkeypatch.setattr(controls, "office_reply", json.dumps(plan))
        job = result(c, submit(c, cid, q))
        assert job["plan"]["inputs"][0]["id"] == original
        assert len(job["request_ids"]) == int(ext == "pptx")
        file = job["files"][0]
        assert file["name"].endswith("." + ext)
        raw = c.get(link(file)).content
        if ext == "pptx":
            assert len(Presentation(BytesIO(raw)).slides) == (5 if "5页" in q else 4)
        if ext == "docx":
            assert msg["body"] in "\n".join(p.text for p in Document(BytesIO(raw)).paragraphs)
    assert submit(c, cid, "把第99版整理为PPT").json()["route"] == "clarify"
