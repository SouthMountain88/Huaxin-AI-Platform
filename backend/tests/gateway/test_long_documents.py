import json
import time
from contextlib import closing

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.model_config import load_model_config
from app.db.models import ApiRequestLog, QuotaPolicy, UsageDaily
from app.gateway.attachments import Store
from app.gateway.extract import LIMIT, Invalid, extract
from app.gateway.protocol import Reject, prepare

from .long_samples import handbook
from .support import BODY, LLM
from .test_access import login
from .test_attachments import ROOT, package, put
from .test_protocol import record

OWNER = (1, 1)
CAPS = {"max_input_bytes": 65536, "max_output_tokens": 16384}
SPEC = load_model_config().models[0]


def upload(s, raw, name="手册.pdf"):
    k, f = s.add(OWNER, name, len(raw))
    f.update(extract(name, raw))
    return {"id": k}


def ask(refs, q="这是什么文档？", history=None):
    return BODY | {
        "attachments": refs,
        "messages": [*(history or []), {"role": "user", "content": q}],
    }


@pytest.fixture(scope="module")
def doc():
    return handbook()


@pytest.mark.parametrize("pages", [61, 108])
def test_large_pdf_overview(pages):
    s = Store()
    refs = [upload(s, handbook(pages))]
    data = ask(refs)
    with pytest.raises(Reject, match="input_too_large"):
        prepare(SPEC, s.expand(OWNER, data), CAPS, "playground", True)
    plan = s.analyze(OWNER, data, SPEC, CAPS)
    assert plan.mode == "overview" and plan.calls == 1
    coverage = plan.coverage[0]
    assert coverage["partial"] and coverage["total"] == pages
    payload = plan.next_payload()
    text = payload["messages"][-1]["content"]
    assert "员工手册" in text and "目录" in text and f"第 {pages} 页" in text
    req, hold, _ = prepare(SPEC, payload, CAPS, "playground", True)
    assert hold == 16384 and req["max_tokens"] == 16384 - plan.stages[0].snapshot["prompt_tokens"]
    assert len(json.dumps(req, ensure_ascii=False).encode()) <= SPEC.max_body_bytes


@pytest.mark.parametrize(
    "q",
    ["第53页说了什么？", "第五十三页有哪些规定？", "第九章有什么规定？", "夜间交通补贴为多少？"],
)
def test_search_followup(doc, q):
    s = Store()
    refs = [upload(s, doc)]
    first = ask(refs)
    s.analyze(OWNER, first, SPEC, CAPS)
    cache = s.items[refs[0]["id"]]["structure"]
    second = ask(refs, q, first["messages"] + [{"role": "assistant", "content": "这是一本手册"}])
    plan = s.analyze(OWNER, second, SPEC, CAPS)
    text = str(plan.next_payload()["messages"])
    assert cache is s.items[refs[0]["id"]]["structure"]
    assert plan.mode == "search" and "87 元" in text and "这是一本手册" in text
    assert "第 53 页" in plan.coverage[0]["labels"]
    assert "第40页第" not in text
    assert text.count("87 元") == 1


def test_restrict_scope_and_missing_location(doc):
    s = Store()
    ref = upload(s, doc)
    ref["parts"] = [0, 1, 2]
    with pytest.raises(Reject, match="location_missing"):
        s.analyze(OWNER, ask([ref], "第53页"), SPEC, CAPS)
    plan = s.analyze(OWNER, ask([ref]), SPEC, CAPS)
    assert plan.coverage[0]["partial"] and plan.coverage[0]["used"] == 3


def test_long_word():
    parts = [f"<p><t>第一章 入职管理 第{i}条 执行手续并按期确认。</t></p>" for i in range(360)]
    parts += ["<p><t>第十八章 调休</t></p>", "<p><t>结转期为 37 日</t></p>"]
    raw = package(
        **{"word/document.xml": "<document><body>" + "".join(parts) + "</body></document>"}
    )
    s = Store()
    ref = upload(s, raw, "员工手册.docx")
    plan = s.analyze(OWNER, ask([ref], "第十八章的结转期？"), SPEC, CAPS)
    assert "37 日" in str(plan.next_payload()) and "段落 362" in plan.coverage[0]["labels"]


def test_large_sheet_and_headers():
    rows = "".join(
        f"<row r='{i}'><c r='A{i}' t='inlineStr'><is><t>{'设备名称' if i == 1 else '特殊管线' if i == 3100 else '常用设备'}</t></is></c><c r='C{i}'><v>{i}</v></c></row>"
        for i in range(1, 3201)
    )
    raw = package(
        **{
            "xl/workbook.xml": "<workbook xmlns:r='test'><sheet r:id='r1' name='资产'/></workbook>",
            "xl/_rels/workbook.xml.rels": "<Relationships><r Id='r1' Target='page.xml'/></Relationships>",
            "xl/page.xml": "<worksheet><sheetData>" + rows + "</sheetData></worksheet>",
        }
    )
    s = Store()
    ref = upload(s, raw, "库存.xlsx")
    plan = s.analyze(OWNER, ask([ref], "特殊管线的数量是多少"), SPEC, CAPS)
    text = plan.next_payload()["messages"][-1]["content"]
    assert (
        all(x in text for x in ("资产", "特殊管线", "设备名称", "3100"))
        and plan.coverage[0]["partial"]
    )


def test_fair_comparison(doc):
    s = Store()
    refs = [upload(s, doc, "甲.pdf"), upload(s, doc, "乙.pdf")]
    task = s.analyze(OWNER, ask(refs, "比较夜间交通补贴"), SPEC, CAPS)
    assert all("第 53 页" in c["labels"] for c in task.coverage)
    assert str(task.next_payload()).count("87 元") == 2


def test_complete_summary_no_overlap_and_max(doc, monkeypatch):
    s = Store()
    refs = [upload(s, doc)]
    body = ask(refs, "请给这份文件做全文总结")
    task = s.analyze(OWNER, body, SPEC, CAPS)
    assert task.mode == "summary" and 2 < len(task.stages) <= LIMIT["summary_batches"]
    assert task.token_limit <= LIMIT["summary_tokens"]
    assert [p.index for stage in task.stages for p in stage.chunks] == list(range(61))
    for stage in task.stages:
        assert stage.ceiling <= 16384
    monkeypatch.setitem(LIMIT, "summary_batches", 1)
    with pytest.raises(Reject, match="summary_limit"):
        s.analyze(OWNER, body, SPEC, CAPS)
    monkeypatch.setitem(LIMIT, "summary_batches", 7)
    monkeypatch.setitem(LIMIT, "summary_tokens", 500)
    with pytest.raises(Reject, match="summary_limit"):
        s.analyze(OWNER, body, SPEC, CAPS)


def test_expiry_cleanup_and_isolation(doc):
    s = Store()
    ref = upload(s, doc)
    task = s.analyze(OWNER, ask([ref]), SPEC, CAPS, True)
    step = {"model": LLM, "analysis_id": task.id, "step": 0}
    for other in [(1, 2), (2, 1)]:
        with pytest.raises(Reject, match="analysis_expired"):
            s.claim(other, step)
    task.until = time.monotonic() - 1
    with pytest.raises(Reject, match="analysis_expired"):
        s.claim(OWNER, step)
    task = s.analyze(OWNER, ask([ref]), SPEC, CAPS, True)
    s.remove(OWNER, ref["id"])
    assert not s.tasks


def test_utf8_boundary_history_and_question(doc):
    s = Store()
    ref = upload(s, doc)
    body = ask(
        [ref],
        "第53页",
        [{"role": "user", "content": "旧" * 18000}, {"role": "assistant", "content": "前轮"}],
    )
    t = s.analyze(OWNER, body, SPEC, CAPS)
    assert t.omitted == 2 and "87 元" in str(t.next_payload())
    body = ask([ref], "第53页")
    length = sum(len(m["content"].encode()) for m in t.next_payload()["messages"])
    s.analyze(OWNER, body, SPEC, CAPS | {"max_input_bytes": length})
    with pytest.raises(Reject, match="evidence_too_large"):
        s.analyze(OWNER, body, SPEC, CAPS | {"max_input_bytes": length - 1})
    with pytest.raises(Reject, match="question_too_large"):
        s.analyze(OWNER, ask([ref], "长" * 21846), SPEC, CAPS)
    assert (
        s.analyze(OWNER, body, SPEC, CAPS | {"max_output_tokens": 380}).describe()["max_tokens"]
        == 380
    )


def test_oversize_damage_and_inflight_guard():
    with pytest.raises(Invalid):
        extract("bad.pdf", b"truncated")
    with pytest.raises(Invalid):
        extract("many.pdf", handbook(121, 1))
    s = Store()
    for _ in range(2):
        s.add(OWNER, "big.pdf", LIMIT["file_bytes"])
    with pytest.raises(Reject):
        s.add((2, 3), "next.pdf", 1)
    with pytest.raises(Reject):
        s.add(OWNER, "last.pdf", 1)


def test_50_mib_http_upload_and_total(inference, doc):
    c, db, *_ = inference
    user, *_ = login(db, "employee")
    with closing(user):
        head, tail = doc.rsplit(b"startxref", 1)
        pad = LIMIT["file_bytes"] - len(doc)
        raw = (
            head
            + (b"%" + b"x" * 1022 + b"\n") * (pad // 1024)
            + b"%"
            + b" " * (pad % 1024 - 2)
            + b"\nstartxref"
            + tail
        )
        assert len(raw) == 50 * 1024 * 1024
        headers = {"Content-Type": "application/pdf", "X-File-Name": "sample.pdf"}
        ids = []
        for _ in range(2):
            r = user.post(ROOT + "files", headers=headers, content=raw, timeout=48)
            assert r.status_code == 200 and len(r.json()["parts"]) == 61
            ids.append(r.json()["id"])
        assert put(user, b"over").status_code == 413
        for k in ids:
            assert user.delete(ROOT + "files/" + k).is_success
        assert not c.get("/internal/concurrency").json()["global"]


@pytest.mark.parametrize("quota", [None, 5])
def test_gateway_summary_billing_and_quota(inference, quota):
    c, db, *_ = inference
    user, uid, *_ = login(db, "employee")
    with closing(user):
        if quota:
            with Session(db) as s, s.begin():
                s.add(QuotaPolicy(user_id=uid, daily_tokens=quota))
        key = put(user, ("销售计划共计二十件。" * 930).encode()).json()["id"]
        body = ask([{"id": key}], "总结全文")
        task = user.post(ROOT + "context", json=body).json()
        assert task["requests"] >= 3
        step = {"model": LLM, "analysis_id": task["analysis_id"], "step": 0}
        url = ROOT + "chat/completions"
        assert user.post(url, json=step).status_code == 409
        step["confirmed"] = True
        charges = []
        for i in range(task["requests"]):
            step["step"] = i
            r = user.post(url, json=step, timeout=10)
            if quota and i == 1:
                assert r.status_code == 429 and r.json()["error"]["code"] == "daily_quota"
                break
            assert r.status_code == 200 and "[DONE]" in r.text, r.text[:150]
            row = record(db, r)
            assert row.token_source == "actual" and row.reserved_tokens is None
            charges.append(row.total_tokens)
            assert user.post(url, json=step).status_code in (404, 409)
        assert len(charges) == (1 if quota else task["requests"])
        with Session(db) as s:
            rows = s.scalars(select(ApiRequestLog).filter_by(user_id=uid, status="succeeded")).all()
            daily = s.scalars(select(UsageDaily).filter_by(user_id=uid)).all()
            assert len(rows) == sum(x.request_count for x in daily) == len(charges)
            assert sum(charges) == sum(x.total_tokens for x in daily)
        assert not c.get("/internal/concurrency").json()["global"]


def test_incomplete_or_unknown_subrequest_cannot_continue(doc):
    s = Store()
    refs = [upload(s, doc)]
    request = ask(refs, "全文总结")
    for reason, source in [("length", "actual"), ("stop", "unknown")]:
        task = s.analyze(OWNER, request, SPEC, CAPS, True)
        step = {"model": LLM, "analysis_id": task.id, "step": 0, "confirmed": True}
        s.claim(OWNER, step)
        assert not s.advance(
            task,
            {"total_tokens": 123, "token_source": source, "status": "succeeded"},
            "not finished",
            reason,
        )
        assert task.id not in s.tasks


def test_five_files_tail_evidence_and_budget():
    s = Store()
    refs = [
        upload(s, ("制度" * 2500 + "领取凭证有效期为六天。").encode(), f"部门{i}.txt")
        for i in range(5)
    ]
    task = s.analyze(OWNER, ask(refs, "对比领取凭证有效期"), SPEC, CAPS)
    assert len(task.coverage) == 5 and str(task.next_payload()).count("六天") == 5
    assert task.stages[0].ceiling <= 16384


def test_reject_expanded_request_bytes_even_if_text_fits(doc):
    s = Store()
    data = ask([upload(s, doc)], "第53页")
    spec = SPEC.model_copy(update={"max_body_bytes": 1800})
    with pytest.raises(Reject, match="evidence_too_large"):
        s.analyze(OWNER, data, spec, CAPS)
