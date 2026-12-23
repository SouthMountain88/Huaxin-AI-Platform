import json
from io import BytesIO
from uuid import uuid4

from pptx import Presentation
from reportlab.pdfgen.canvas import Canvas

from app.gateway.mock import controls

from .test_office import keep, link, wait
from .test_office import office as office_fixture
from .test_planning import result, submit

office = office_fixture


def test_bound_pages_and_manual_retry(office, monkeypatch):
    c, cid, *_ = office
    pdf = BytesIO()
    canvas = Canvas(pdf)
    canvas.drawString(60, 600, "OHT training: check signal before starting")
    canvas.save()
    f = wait(c, keep(c, cid, pdf.getvalue(), "sample.pdf"))["files"][0]
    instruction = "根据这份天车文档，制作一份5页的ppt供新人培训展示学习"
    first = result(c, submit(c, cid, instruction, [f["id"]]), "failed")
    assert first["error"] == "slide_page_count" and not first["files"]
    assert first["timeline"][-1] == "规划幻灯片内容" and len(first["request_ids"]) == 1
    plan = {
        "title": "天车操作培训",
        "style": "培训",
        "audience": "新人",
        "pages": [
            {
                "kind": "point" if i < 3 else "summary",
                "title": title,
                "points": ["启动前检查信号"],
                "sources": [1],
            }
            for i, title in enumerate(["设备介绍", "操作前", "复核", "回顾"])
        ],
    }
    monkeypatch.setattr(controls, "office_reply", json.dumps(plan, ensure_ascii=False))
    key = str(uuid4())
    job = result(c, submit(c, cid, instruction, [f["id"]], key))
    again = result(c, submit(c, cid, instruction, [f["id"]], key))
    assert job["id"] == again["id"] != first["id"]
    assert len(job["request_ids"]) == 1 and job["request_ids"] == again["request_ids"]
    assert job["plan"]["inputs"] == first["plan"]["inputs"]
    assert len(Presentation(BytesIO(c.get(link(job["files"][0])).content)).slides) == 5
    assert c.get(link(f)).content == pdf.getvalue()
