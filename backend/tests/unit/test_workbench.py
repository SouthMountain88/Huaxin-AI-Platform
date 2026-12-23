import pytest

from app.gateway.protocol import Reject
from app.office.capacity import OUTPUT_BYTES
from app.office.reduction import chapter
from app.office.routing import sheet_instruction


def test_excel_words():
    query = sheet_instruction(
        "统计金额列，按工号关联，按部门分组，筛选城市=深圳，按金额降序，生成Excel和PDF"
    )
    assert query.where == {"城市": "深圳"} and query.join == "工号"
    assert query.descending and query.group == "部门" and query.sort == "金额"
    assert sheet_instruction("统计金额列，筛选大于50，生成Excel") is None
    query = sheet_instruction("同表头追加，统计结果列合格率，按月，去重，生成 Word")
    assert query.mode == "pass" and query.stack and query.deduplicate and query.month == "日期"


def test_word_chapter():
    before = "第一章 前言\n" + "说明" * 3000 + "\n"
    body = "第二章 方法\n核实\n"
    after = "第三章 计划\n后续"
    assert chapter(before + body + after, "修改第二章内容") == (before, body, after)
    with pytest.raises(Reject):
        chapter(body + body, "修改第二章内容")
    assert OUTPUT_BYTES == 8388608
