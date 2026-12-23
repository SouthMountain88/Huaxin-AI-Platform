"""Authenticated requests with fixed model replies, real workers and real LibreOffice."""

import hashlib
import io
import json
import time
from pathlib import Path

import pytest
from pptx import Presentation

from app.gateway.mock import controls

from .slides_data import materials, plans
from .test_office import get, keep, link, wait
from .test_office import office as office_fixture
from .test_planning import submit

office = office_fixture
ROOT = Path(__file__).resolve().parents[3] / ".local" / "office74-samples"


def finished(c, response, status="succeeded"):
    assert response.status_code == 202 and "id" in response.json(), response.text
    for _ in range(800):
        job = get(c, response.json()["id"])
        if job["status"] not in {"queued", "running"}:
            break
        time.sleep(0.12)
    assert job["status"] == status, (job["status"], job["error"], job["receipts"])
    if status == "succeeded":
        assert [r["step"] for r in job["receipts"]] == job["plan"]["steps"]
    else:
        assert not job["files"]
    return job


def download(c, f):
    response = c.get(link(f))
    assert response.status_code == 200
    assert hashlib.sha256(response.content).hexdigest() == f["sha256"]
    return response.content


@pytest.mark.parametrize(
    ("name", "text", "inputs"),
    [
        ("safety", "生成新员工安全培训 PPT 和 PDF，采用培训风格", []),
        ("sales", "统计金额（元）列并生成经营分析 PPT 和 PDF", ["sales.xlsx"]),
        ("work", "联合两份资料生成部门总结 PPT 和 PDF", ["work.docx", "review.pdf"]),
        ("tech", "根据 Word 生成科技风格 PPT 和 PDF，使用首幅插图", ["flow.docx"]),
    ],
)
def test_decks(office, monkeypatch, tmp_path, name, text, inputs):
    c, cid, *_ = office
    ROOT.mkdir(exist_ok=True, parents=True)
    if inputs:
        materials(tmp_path)
    ids = []
    for filename in inputs:
        raw = (tmp_path / filename).read_bytes()
        f = wait(c, keep(c, cid, raw, filename))["files"][0]
        assert download(c, f) == raw
        ids.append(f["id"])
        (ROOT / filename).write_bytes(raw)
    monkeypatch.setattr(controls, "office_reply", json.dumps(plans[name], ensure_ascii=False))
    job = finished(c, submit(c, cid, text, ids))
    assert len(job["request_ids"]) == 1
    assert job["plan"]["formats"] == ["pptx", "pdf"]
    deck, pdf = job["files"]
    raw = download(c, deck)
    binary = download(c, pdf)
    assert binary.startswith(b"%PDF")
    pres = Presentation(io.BytesIO(raw))
    assert len(pres.slides) == 1 + len(plans[name]["pages"])
    if name == "sales":
        chart = next(o.chart for o in pres.slides[3].shapes if o.has_chart)
        assert list(chart.series[0].values) == [1200, 2200, 3200]
        table = next(o.table for o in pres.slides[4].shapes if o.has_table)
        assert table.cell(2, 1).text == "13200"
    (ROOT / (name + ".pptx")).write_bytes(raw)
    (ROOT / (name + ".pdf")).write_bytes(binary)
    if name == "sales":
        v = finished(c, submit(c, cid, "将上一份 PPT 第3页标题改为《样本金额概览》"))
        assert not v["request_ids"]
        f = v["files"][0]
        assert f["parent_id"] == deck["id"] and f["version"] == 2
        assert download(c, deck) == raw
        changed = download(c, f)
        updated = Presentation(io.BytesIO(changed))
        assert submit(c, cid, "将第3页标题改为《重复修改》", [deck["id"]]).status_code == 409
        move = finished(c, submit(c, cid, "将第4页移动到第2页", [f["id"]]))
        assert not move["request_ids"] and move["files"][0]["version"] == 3
        assert download(c, f) == changed
        assert any(
            o.has_chart
            for o in Presentation(io.BytesIO(download(c, move["files"][0]))).slides[1].shapes
        )
        assert any(o.has_text_frame and o.text == "样本金额概览" for o in updated.slides[2].shapes)
        assert any(o.has_chart for o in updated.slides[3].shapes)
        assert (
            submit(c, cid, "将第3页标题改为《复核》 PPT", [deck["id"]]).json().get("route")
            == "clarify"
        )
    if name == "tech":
        assert len([s for s in pres.slides[1].shapes if s.shape_type == 13]) == 2


def test_pdf_only_and_rejected_plan(office, monkeypatch, tmp_path):
    c, cid, *_ = office
    materials(tmp_path)
    f = wait(c, keep(c, cid, (tmp_path / "review.pdf").read_bytes(), "source.pdf"))["files"][0]

    def run(reply, expected):
        monkeypatch.setattr(controls, "office_reply", json.dumps(reply, ensure_ascii=False))
        job = finished(c, submit(c, cid, "把 PDF 转为演示文稿", [f["id"]]), expected)
        assert len(job["request_ids"]) == 1
        return job

    plan = {
        "title": "工单复盘",
        "audience": "部门例会",
        "style": "商务",
        "pages": [
            {"kind": "agenda", "title": "复盘范围", "points": ["报修、交接与抽查"], "sources": [1]},
            {
                "kind": "point",
                "title": "报修与交接",
                "points": ["补充设备编号、发生时间和现象。", "明确负责人并记录复核结果。"],
                "sources": [1],
            },
            {
                "kind": "summary",
                "title": "下期安排",
                "points": ["确认每周抽查的负责人和反馈时间。"],
                "sources": [1],
            },
        ],
    }
    bad = run(plan | {"tool": "external"}, "failed")
    assert bad["error"] == "invalid_slide_plan"
    ok = run(plan, "succeeded")
    assert len(ok["files"]) == 1
    ppt = Presentation(io.BytesIO(download(c, ok["files"][0])))
    assert len(ppt.slides) == 4 and "source.pdf" in ppt.slides[1].notes_slide.notes_text_frame.text
