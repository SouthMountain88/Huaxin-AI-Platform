"""Keep source formats and business periods out of output/version choices."""

import pytest

from app.office.routing import formats, needs_source, requested_version, route


@pytest.mark.parametrize(
    ("instruction", "outputs"),
    [
        ("根据培训.pdf生成 Word 手册", ["docx"]),
        ("用 Word 原始材料制作 PDF 简报", ["pdf"]),
        ("把 PPT 整理成 Word 和 PDF", ["docx", "pdf"]),
        ("根据 accounts.xlsx 统计金额并输出 PDF", ["pdf"]),
        ("将 Word 转换为 PDF", ["pdf"]),
        ("生成 Word 和 PDF", ["docx", "pdf"]),
        ("根据 Word 材料生成 PPT", ["pptx"]),
        ("根据 PDF 生成可编辑的演示文稿和 PDF", ["pptx", "pdf"]),
        ("制作新员工培训课件", ["pptx"]),
        ("根据 Word 材料生成 XLSX", []),
    ],
)
def test_targets(instruction, outputs):
    assert formats(instruction, route(instruction)) == outputs


def test_period_is_not_a_version():
    assert not needs_source("根据文字要求生成 Word")
    assert not needs_source("用 Word 写一份报告")
    assert needs_source("根据 PDF 生成 Word 手册")
    assert requested_version("生成第1季度的安全报告 Word") is None
    assert requested_version("修改第 1 版 Word") == 1
    assert requested_version("修改报告V2") == 2
    assert requested_version("将 report-0123456789-v1.docx 转成 PDF") == 1


def test_negation_and_help_do_not_start_tasks():
    assert route("不要转换为 PDF，请说明流程") == "chat"
    assert route("怎样生成 PPT？") == "chat"
    assert route("仅分析，不要导出 Word", True) == "analysis"
