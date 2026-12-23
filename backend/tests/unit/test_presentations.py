import io
import json
from copy import deepcopy
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from openpyxl import load_workbook
from pptx import Presentation

from app.gateway.extract import Invalid, extract
from app.gateway.protocol import Reject
from app.office import presentation, rendering, slides
from tests.gateway.slides_data import plans


@pytest.fixture(scope="module")
def chart(tmp_path_factory):
    f = tmp_path_factory.mktemp("deck")
    doc = f / "sales.pptx"
    stats = {
        "column": "金额（元）",
        "range": "全列",
        "count": 6,
        "sum": "13200",
        "mean": "2200.00",
        "min": "1200",
        "max": "3200",
    }
    draft = slides.checked(json.dumps(plans["sales"]), {"intent": "compute"}, [stats], "")
    presentation.compose(doc, draft, [{"name": "sales.xlsx"}])
    return doc


def rewrite(raw, part, change):
    out = io.BytesIO()
    with ZipFile(io.BytesIO(raw)) as z, ZipFile(out, "w", ZIP_DEFLATED) as w:
        assert part in z.namelist()
        for n in z.namelist():
            b = z.read(n)
            if n == part:
                before = b
                b = change(b)
                assert b != before
            w.writestr(n, b)
    return out.getvalue()


def test_native(chart):
    raw = chart.read_bytes()
    assert len(extract("slides.pptx", raw)["blocks"]) == 7
    with ZipFile(chart) as z:
        book = load_workbook(
            io.BytesIO(z.read("ppt/embeddings/Microsoft_Excel_Sheet1.xlsx")), read_only=True
        )
        assert list(book.active.values)[1:] == [
            ("最小值", 1200),
            ("平均值", 2200),
            ("最大值", 3200),
        ]
        book.close()


@pytest.mark.parametrize(
    "part,change",
    [
        ("ppt/printerSettings/printerSettings1.bin", lambda b: b + b"x"),
        (
            "ppt/_rels/presentation.xml.rels",
            lambda b: b.replace(b'/printerSettings"', b'/control"'),
        ),
        ("ppt/charts/_rels/chart1.xml.rels", lambda b: b.replace(b'/package"', b'/oleObject"')),
        (
            "ppt/charts/_rels/chart1.xml.rels",
            lambda b: b.replace(b"Target=", b'TargetMode="External" Target='),
        ),
        ("[Content_Types].xml", lambda b: b.replace(b"spreadsheetml.sheet", b"macroEnabled")),
        ("ppt/embeddings/Microsoft_Excel_Sheet1.xlsx", lambda b: b"invalid"),
        (
            "ppt/embeddings/Microsoft_Excel_Sheet1.xlsx",
            lambda b: rewrite(
                b, "xl/worksheets/sheet1.xml", lambda v: v.replace(b"</c>", b"<f>1</f></c>", 1)
            ),
        ),
        (
            "ppt/embeddings/Microsoft_Excel_Sheet1.xlsx",
            lambda b: rewrite(b, "xl/styles.xml", lambda v: v + b" " * 3000000),
        ),
        ("ppt/slides/slide1.xml", lambda b: b.replace(b"</p:sld>", b"<p:oleObj/></p:sld>")),
    ],
)
def test_reject(chart, part, change):
    with pytest.raises(Invalid):
        extract("a.pptx", rewrite(chart.read_bytes(), part, change))


@pytest.mark.parametrize(
    "field,value",
    [("tool", "cmd"), ("file_id", "x"), ("style", "other"), ("title", "增长率99%"), ("pages", [])],
)
def test_bad_plan(field, value):
    plan = deepcopy(plans["sales"])
    plan[field] = value
    with pytest.raises(Reject):
        slides.checked(json.dumps(plan), {"intent": "compute"}, [{}], "")


def test_reorder_text(chart, tmp_path):
    tmp = tmp_path / "changed.pptx"
    dest = tmp_path / "reordered.pptx"
    presentation.revise(
        chart, tmp, slides.edit_spec("将第2页“按订单金额列统计有效记录。”改为“统计有效订单。”")
    )
    with ZipFile(chart) as old, ZipFile(tmp) as new:
        assert [p for p in old.namelist() if old.read(p) != new.read(p)] == [
            "ppt/slides/slide2.xml"
        ]
    presentation.revise(tmp, dest, slides.edit_spec("将第4页移动到第2页"))
    pages = Presentation(dest).slides
    assert any(o.has_chart for o in pages[1].shapes)
    assert any(o.has_text_frame and o.text == "统计有效订单。" for o in pages[2].shapes)
    assert len(extract("v.pptx", dest.read_bytes())["blocks"]) == 7
    with pytest.raises(ValueError):
        presentation.revise(chart, tmp_path / "bad.pptx", ["move", "8", "2"])


def test_long(tmp_path):
    rendering.write(
        tmp_path / "input.json",
        {
            "intent": "rebuild",
            "text": "生成PPT",
            "sources": [{"name": "a.docx", "blocks": [["段落1", "材" * 5401]]}],
        },
    )
    rendering.collect(tmp_path)
    assert rendering.read(tmp_path / "material.json") == {"error": "narrow_scope"}


def test_source_limits():
    plan = deepcopy(plans["tech"])
    plan["pages"][1]["sources"] = [2]
    with pytest.raises(Reject):
        slides.checked(json.dumps(plan), {"intent": "rebuild"}, ["原件"], "使用图片")
