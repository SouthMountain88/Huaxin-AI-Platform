import pytest

from app.office.followup import hint
from app.office.routing import formats, route

CASES = {
    "chat": "你可以做ppt吗 你拥有制作ppt的能力 支持Excel分析吗 能生成Word文件吗 什么是PPT PPT是什么 怎么生成Word 你好 不要生成PPT 不用制作Word 能做演示稿吗 这份文件可以转换成Word吗 能否生成PDF 你会做PPT吗 可以做Excel吗",
    "generate": "以word形式发我 给我一个PDF版本 生成一份培训PPT 做个PPT 再给我一份对应讲稿 创建Word 生成ppt和对应讲稿 帮我写一份报告 做一个PPT 给我一份word",
    "rebuild": "把刚才的内容做成PPT 上面的分析生成Excel 将前面的方案整理成报告 把上一份PPT精简到4页 将两份资料整理成手册 把这个模块总结为pptx展示形式然后发我",
    "convert": "把文件转为word 转换成pdf",
    "edit": "保留原来的内容，增加签到要求 修改上一份Word",
    "clarify": "处理一下 帮我处理",
}


@pytest.mark.parametrize("q,k", [(q, k) for k, qs in CASES.items() for q in qs.split()])
def test_semantics(q, k):
    assert route(q) == k


def test_capabilities():
    assert "PPTX" in hint(True) and "PPTX" not in hint(False)
    assert formats("根据手册制作产品PPT，配参考讲稿", "generate") == ["pptx", "docx"]


@pytest.mark.parametrize(
    "q,k",
    [
        ("请问平台支持制作演示文稿吗？", "chat"),
        ("你能不能导出PDF？", "chat"),
        ("怎样编辑演示文稿", "chat"),
        ("暂不输出文件", "chat"),
        ("请给我一个PDF版本", "generate"),
        ("将上述结论做成演示稿", "rebuild"),
        ("据此写一份简报", "generate"),
        ("帮忙制作一份月报PPT并配参考讲稿", "generate"),
        ("把两份附件整理为报告", "rebuild"),
        ("麻烦转成Word", "convert"),
    ],
)
def test_holdout(q, k):
    assert route(q) == k


def test_cover_and_table(tmp_path):
    from docx import Document

    from app.office import documents, slides

    d = {
        "title": "GradAgent 面向半导体工厂的智能设备开发与数据治理产品介绍",
        "style": "科技",
        "audience": "新人",
        "pages": [
            {"kind": k, "title": t, "points": ["测试"], "sources": [1]}
            for k, t in zip(["point", "point", "summary"], ["目标", "功能", "总结"], strict=True)
        ],
    }
    import json

    assert (
        slides.checked(json.dumps(d), {"intent": "rebuild"}, ["测试"], "产品")["deck"]["title"]
        == d["title"]
    )
    path = tmp_path / "answer.docx"
    data = {
        "answer": True,
        "title": "回答",
        "paragraphs": ["# 总结", "- 事项", "|日期|结果|", "|---|---|", "|今天|完成|"],
    }
    documents.word(path, data)
    documents.verify_word(path, data)
    assert Document(path).tables[0].cell(1, 1).text == "完成"
