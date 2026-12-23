"""Phase 7.5 synthetic fixtures, through the actual authenticated download path."""

import hashlib
import io
import time
from pathlib import Path
from uuid import uuid4

import pypdfium2 as pdf
import pytest
import xlsxwriter
from docx import Document
from openpyxl import load_workbook
from pptx import Presentation

from .test_office import get, keep, link
from .test_office import office as office_fixture
from .test_planning import URL

office = office_fixture
DEST = Path(__file__).resolve().parents[3] / ".local" / "office75-samples"


def book(sheets):
    buf = io.BytesIO()
    with xlsxwriter.Workbook(buf, {"in_memory": True}) as wb:
        for name, rows in sheets.items():
            sheet = wb.add_worksheet(name)
            for idx, row in enumerate(rows):
                sheet.write_row(idx, 0, row)
            if name == "报销":
                for n in range(1, len(rows)):
                    sheet.write_formula(n, 3, f"=SUM(B{n + 1}:C{n + 1})", None, 999)
    return buf.getvalue()


def example(name):
    if name == "quality":
        rows = [["日期", "批次", "结果"]]
        for mon, ok in [("2025-03", 7), ("2026-01", 8), ("2026-02", 9), ("2026-03", 10)]:
            rows.extend(
                [[mon + "-15", f"{mon}-{i}", "合格" if i < ok else "不合格"] for i in range(10)]
            )
        return (
            {"qa.xlsx": book({"检验": rows})},
            {"value": "结果", "mode": "pass", "month": "日期"},
            "Excel、Word、PPT 和 PDF",
            30 + 4,
        )
    if name == "departments":
        return (
            {
                "orders.csv": "部门,渠道,金额\n研发,直销,21000\n运维,代理,10000\n研发,代理,9000\n技术服务,直销,15000\n运维,直销,5000\n".encode()
            },
            {
                "value": "金额",
                "mode": "amount",
                "group": "部门",
                "cross": "渠道",
                "sort": "金额",
                "descending": True,
            },
            "Excel、Word、PPT",
            60000,
        )
    if name == "joined":
        return (
            {
                "stock.xlsx": book(
                    {
                        "东仓": [["编码", "数量"], ["A", 20], ["B", 5]],
                        "西仓": [["编码", "数量"], ["B", 12], ["C", 8]],
                    }
                ),
                "mapping.csv": "编码,类别\nA,辅料\nB,备件\nC,辅料\n".encode(),
            },
            {
                "value": "数量",
                "stack": True,
                "join": "编码",
                "group": "类别",
                "add": {"复核": "待核"},
                "rename": {"编码": "货号"},
            },
            "Excel 和 PDF",
            45,
        )
    return (
        {
            "fees.xlsx": book(
                {
                    "报销": [
                        ["费用类型", "净额", "税额", "含税金额"],
                        ["交通", 10.11, 0.01],
                        ["办公", 20.22, 0.02],
                        ["交通", 30.33, 0.03],
                    ]
                }
            )
        },
        {"value": "含税金额", "mode": "amount", "group": "费用类型"},
        "Excel、Word 和 PDF",
        60.72,
    )


def done(c, r):
    assert r.status_code == 202 and "id" in r.json(), r.text
    for _ in range(800):
        j = get(c, r.json()["id"])
        if j["status"] not in ("queued", "running"):
            assert j["status"] == "succeeded", (j["error"], j["receipts"])
            return j
        time.sleep(0.1)
    pytest.fail("timeout")


@pytest.mark.parametrize("name", ["quality", "departments", "joined", "expenses"])
def test_deliver(office, name):
    c, cid, *_ = office
    inputs, q, formats, total = example(name)
    files = [done(c, keep(c, cid, v, k))["files"][0] for k, v in inputs.items()]
    params = {
        "conversation_id": cid,
        "submission_id": str(uuid4()),
        "inputs": [f["id"] for f in files],
        "text": "统计数据并生成" + formats + " 报告",
        "sheet": q,
    }
    j = done(c, c.post(URL, json=params))
    assert not j["request_ids"] and c.post(URL, json=params).json()["id"] == j["id"]
    assert [r["step"] for r in j["receipts"]] == j["plan"]["steps"]
    assert len(j["files"]) == sum(t in formats for t in ("Excel", "Word", "PPT", "PDF"))
    DEST.mkdir(parents=True, exist_ok=True)
    for f, src in zip(files, inputs.values(), strict=True):
        assert c.get(link(f)).content == src
    for f in j["files"]:
        data = c.get(link(f)).raise_for_status().content
        assert hashlib.sha256(data).hexdigest() == f["sha256"]
        fmt = f["name"].split(".")[-1]
        raw = io.BytesIO(data)
        if fmt == "xlsx":
            wb = load_workbook(raw, data_only=True)
            assert wb.active["C7"].value == total and wb.active._charts
            assert load_workbook(io.BytesIO(data)).active["C7"].value.startswith("=SUM(")
            if name == "quality":
                assert wb.active["C14"].value == 0.85
                assert wb["月度"]["B5"].value == 1
            elif name == "departments":
                assert wb["分组"]["B2"].value == 30000 and wb["交叉统计"].max_row == 6
            elif name == "joined":
                assert wb["分组"]["B2"].value == 28 and wb["处理明细"]["A1"].value == "货号"
            else:
                assert wb["公式核对"]["C2"].value == "999" and wb["公式核对"]["D2"].value == 10.12
        elif fmt == "pptx":
            shapes = [o for s in Presentation(raw).slides for o in s.shapes]
            assert any(o.has_chart for o in shapes)
            assert next(o.table for o in shapes if o.has_table).cell(2, 1).text == f"{total:.2f}"
            if name == "quality":
                assert next(o.chart for o in shapes if o.has_chart).series[0].values == (
                    70.0,
                    80.0,
                    90.0,
                    100.0,
                )
                assert any("85.00%" in o.text for o in shapes if o.has_text_frame)
        else:
            if fmt == "docx":
                body = "".join(p.text for p in Document(raw).paragraphs)
            else:
                with pdf.PdfDocument(data) as doc:
                    body = "".join(p.get_textpage().get_text_bounded() for p in doc)
            assert f"{total:.2f}" in body
            if name == "quality":
                assert "85.00%" in body
        (DEST / f"{name}.{fmt}").write_bytes(data)


def test_atomic_sheet_publication(office, monkeypatch):
    from app.office import storage

    from .test_planning import result, submit

    c, cid, *_ = office
    data = "部门,金额\n甲,2\n乙,3".encode()
    src = done(c, keep(c, cid, data, "money.csv"))["files"][0]
    args = [src["id"]]
    request = "统计金额列按部门分组生成 Excel 和 Word"
    base = storage.publish
    persisted = []

    def interrupt(path, kind, fid):
        if path.suffix == ".docx":
            raise OSError("simulated")
        persisted.append(fid)
        base(path, kind, fid)

    monkeypatch.setattr(storage, "publish", interrupt)
    job = result(c, submit(c, cid, request, args), "failed")
    assert not job["files"] and not job["request_ids"] and len(persisted) == 1
    assert not storage.path("result", persisted[0]).exists()
    assert c.get(link(src)).content == data


def test_natural_xlsx(office):
    from .test_planning import submit

    c, cid, *_ = office
    data = "部门,金额\n甲,2\n乙,3".encode()
    src = done(c, keep(c, cid, data, "money.csv"))["files"][0]
    j = done(c, submit(c, cid, "统计金额列按部门分组生成 Excel", [src["id"]]))
    x = load_workbook(io.BytesIO(c.get(link(j["files"][0])).content), data_only=True)
    assert x["分组"]["A2"].value == "乙" and x.active["C7"].value == 5
    assert not j["request_ids"]
