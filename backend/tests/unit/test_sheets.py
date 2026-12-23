import time
from decimal import Decimal as D
from threading import Event

import psutil
import pytest
import xlsxwriter
from openpyxl import load_workbook
from pydantic import ValidationError

from app.office import rendering, tools
from app.office.planner import contains_number
from app.office.sheet_reports import confirm, run
from app.office.sheets import Query, analyse, compute, number, prepare


def tab(tmp_path, body, **params):
    (tmp_path / "s0").write_bytes(body.encode())
    return compute(tmp_path, [{"name": "a.csv"}], Query(value="值", **params))


def test_range(tmp_path):
    tables, rows, _, f = tab(
        tmp_path,
        "部门,值,备注\n乙,10,Y\n甲,12,Y\n乙,2,Y\n乙,2,Y\n乙,,Y\n乙,80,Y",
        where={"部门": "乙"},
        end=6,
        sort="值",
        drop=["备注"],
        rename={"部门": "单位"},
        add={"状态": "待查"},
        deduplicate=True,
    )
    assert rows[0] == {"单位": "乙", "值": "2", "状态": "待查"}
    assert f["metrics"]["合计"] == 12 and "排除 1" in f["quality"] and "重复行 1" in f["quality"]
    assert len(tables[0][2]) == 5


def test_precision(tmp_path):
    f = tab(tmp_path, "值\n0.105\n0.204\n0.215\n", mode="amount")[-1]
    assert f["metrics"]["合计"] == D(".53")
    assert f["metrics"]["中位数"] == D(".20")
    assert number("12.5%") == D(".125")
    assert number("￥1,000.03") == D("1000.03")


def test_months(tmp_path):
    f = tab(tmp_path, "月,值\n2025-05,100\n2026-04,80\n2026-05,120", month="月")[-1]
    assert f["months"][-1][2:] == [D(".5"), D(".2")]
    assert f["months"][1][2:] == [None, None]


def test_ratios(tmp_path):
    f = tab(
        tmp_path,
        "月,值,总数\n2026-01,0,0\n2026-02,9,10\n2026-02,1,10",
        month="月",
        mode="ratio",
        denominator="总数",
    )[-1]
    assert f["months"][0][1] is None and f["months"][1][2] is None
    assert f["metrics"]["比率"] == D(".5")


def test_groups(tmp_path):
    f = tab(tmp_path, "组,类,值\nB,b,1\nA,b,3\nB,c,2", group="组", cross="类")[-1]
    assert len(f["cross"]) == 3 and [r[-1] for r in f["groups"]] == [1, 1]
    assert all(r[3] == D(".5") for r in f["groups"])


def test_variance():
    f = analyse([{"x": x} for x in (1, 3)], Query(value="x"), 0)
    assert f["metrics"]["总体方差"] == f["metrics"]["总体标准差"] == 1
    assert "标准差 1 行" in analyse([{"x": 1}] * 15 + [{"x": 100}], Query(value="x"), 0)["quality"]


@pytest.mark.parametrize("bad", ["=CMD()", "NaN", "1,2", "1e100", "12万元", "0.0000000000001"])
def test_bad(bad):
    with pytest.raises(ValueError):
        number(bad)


@pytest.mark.parametrize("values", [[1, 1], [2], [None]])
def test_join_reject(values):
    with pytest.raises(ValueError, match="sheet_join"):
        prepare(
            [("a", ["id", "值"], [{"id": 1, "值": 0}]), ("b", ["id"], [{"id": x} for x in values])],
            Query(join="id", value="值"),
        )


@pytest.mark.parametrize("formula", ["=A2*2", "=SUM(B2:B2)", "=INDIRECT(A2)", "=SUM(A2:B3)"])
def test_unsupported(tmp_path, formula):
    with xlsxwriter.Workbook(tmp_path / "s0") as b:
        w = b.add_worksheet()
        w.write_row(0, 0, ["净额", "金额"])
        w.write_row(1, 0, [2, formula])
    with pytest.raises(ValueError, match="unsupported_formula"):
        compute(tmp_path, [{"name": "x.xlsx"}], Query(value="金额"))


def test_bad_cache(tmp_path):
    rendering.write(tmp_path / "expected.json", ["42"])
    with xlsxwriter.Workbook(tmp_path / "checked.xlsx") as b:
        b.add_worksheet().write(0, 1, 999)
    with pytest.raises(ValueError, match="formula_mismatch"):
        confirm(tmp_path)


def test_injection(tmp_path):
    (tmp_path / "s0").write_bytes("备注,收入\n=2+2,6\n".encode())
    rendering.write(
        tmp_path / "input.json",
        {"sources": [{"name": "x.csv"}], "sheet": {"value": "收入"}, "formats": ["xlsx"]},
    )
    run(tmp_path)
    wb = load_workbook(tmp_path / "out.xlsx")
    assert wb["来源1"]["A2"].data_type == "s"
    with pytest.raises(ValidationError):
        Query(value="收入", command="x")


def test_lexical_one():
    assert not contains_number("逐一复核样本")
    assert contains_number("较上期增长一倍")


def test_large(tmp_path):
    import os
    import stat
    from uuid import uuid4

    stage = tmp_path / uuid4().hex
    with xlsxwriter.Workbook(tmp_path / "s0", {"constant_memory": True}) as b:
        w = b.add_worksheet()
        w.write_row(0, 0, ["编号", "金额", "部门"])
        for i in range(1, 10001):
            w.write_row(i, 0, [i, i % 100, "A" if i % 2 else "B"])
    rendering.write(
        tmp_path / "input.json",
        {
            "sources": [{"name": "orders.xlsx"}],
            "sheet": {"value": "金额", "group": "部门"},
            "formats": ["xlsx"],
        },
    )
    usage = {"cpu": 0, "rss": 0, "disk": 0}
    root = psutil.Process()

    def sample():
        cpu = 0
        rss = 0
        for p in root.children(recursive=True):
            try:
                t = p.cpu_times()
                cpu += t.user + t.system
                rss += p.memory_info().rss
            except psutil.NoSuchProcess:
                pass
        usage["cpu"] = max(usage["cpu"], cpu)
        usage["rss"] = max(usage["rss"], rss)
        # Workbook packaging unlinks scratch parts while this sampler runs.
        # Take type and size from one stat. Persistent outputs are asserted below.
        size = 0
        with os.scandir(tmp_path) as entries:
            for entry in entries:
                try:
                    info = entry.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue
                if stat.S_ISREG(info.st_mode):
                    size += info.st_size
        usage["disk"] = max(usage["disk"], size)

    class Meter(Event):
        def wait(self, timeout=None):
            sample()
            return super().wait(timeout)

    start = time.monotonic()
    tools.run(
        tools.Work(
            "sheet.report",
            tools.Context(stage, {"step": "sheet"}, None),
            Meter(),
            35,
            512 << 20,
            lambda _: None,
        )
    )
    print("10000 rows", usage, time.monotonic() - start)
    assert usage["rss"] and usage["rss"] < 512 << 20
    assert rendering.read(tmp_path / "facts.json")["metrics"]["合计"] == "495000"
    assert (tmp_path / "out.xlsx").stat().st_size < 4 << 20


def test_pick_sheet(tmp_path):
    with xlsxwriter.Workbook(tmp_path / "s0") as b:
        b.add_worksheet("说明").write(0, 0, "说明")
        w = b.add_worksheet("月报")
        w.write(0, 0, "模拟记录")
        w.write_row(1, 0, ["日期", "金额"])
        w.write_row(2, 0, ["2026-01-01", 123])
    f = compute(tmp_path, [{"name": "one.xlsx"}], Query(value="金额", sheets=["月报"]))[-1]
    assert f["metrics"]["合计"] == 123


def test_limits(tmp_path):
    with pytest.raises(ValueError, match="sheet_limit"):
        tab(tmp_path, "值\n" + "1\n" * 20001)
    with pytest.raises(ValueError, match="sheet_header"):
        tab(tmp_path, "值,值\n1,2")


def test_decimal_bad_date(tmp_path):
    with pytest.raises(ValueError):
        tab(tmp_path, "日期,值\n2026-02-29,55", month="日期")


def test_route_without_model():
    from uuid import uuid4

    from app.office.routing import Intent, report

    spec = Intent(
        text="统计金额列按部门分组生成 Excel、Word、PPT 和 PDF",
        conversation_id=uuid4(),
        submission_id=uuid4(),
    )
    selected = [{"name": "sample.csv", "kind": "original"}]
    args, live = report(spec, selected, "hash", None, [])
    assert args["formats"] == ["xlsx", "docx", "pptx", "pdf"]
    assert live.sheet["value"] == "金额" and live.sheet["group"] == "部门"
    assert "report.build" not in args["steps"]
    spec.text = "统计金额列合并并生成 Excel"
    assert report(spec, selected, "hash", None, [])["route"] == "clarify"


def test_snapshot_types(tmp_path):
    from datetime import datetime

    (tmp_path / "s0").write_bytes("日期,占比\n2026-01-01,12.5%\n2026-02-01,25%\n".encode())
    rendering.write(
        tmp_path / "input.json",
        {
            "sources": [{"name": "p.csv"}],
            "sheet": {"value": "占比", "month": "日期"},
            "formats": ["xlsx"],
        },
    )
    run(tmp_path)
    b = load_workbook(tmp_path / "out.xlsx")
    w = b["处理明细"]
    assert w["A2"].value == datetime(2026, 1, 1)
    assert w["B2"].value == 0.125 and "%" in w["B2"].number_format
    assert w.auto_filter.ref == "A1:B3" and w.freeze_panes == "B2"
    assert b.active["C7"].value == "=SUM('计量依据'!A2:A3)"


def test_claim_guard():
    from app.office.slides import metric_story

    obj = {
        "stats": {"column": "销售额"},
        "deck": {
            "title": "翻倍",
            "pages": [
                {"kind": "chart", "title": "销售趋势", "notes": "因天气改善", "points": ["逐笔"]},
                {"kind": "table", "title": "原始数据"},
            ],
        },
    }
    d = metric_story(obj)["deck"]
    assert d["pages"][0]["title"] == "最小值、平均值与最大值"
    assert d["pages"][1]["title"] == "统计汇总"
    assert "天气" not in str(d) and "翻倍" not in str(d)
