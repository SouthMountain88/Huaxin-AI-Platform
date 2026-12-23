import json

import pytest
from pptx import Presentation

from app.gateway.protocol import Reject
from app.office import layout, presentation, slides


def sample(v, kind="point", total=4):
    return {
        "title": "工业网络与边缘计算技术手册",
        "audience": "工程人员",
        "style": "科技",
        "pages": [
            {
                "title": "主题" + chr(65 + i),
                "kind": "summary" if i == total - 2 else kind,
                "points": v,
            }
            for i in range(total - 1)
        ],
    }


def plan(d, n=4):
    return slides.checked(json.dumps(d), {"intent": "generate", "slide_total": n}, [], "")


@pytest.mark.parametrize(
    "value",
    [
        "读写 I/O 与 TCP/IP",
        "C:" + chr(92) + "workspace" + chr(92) + "项目",
        "https://docs.example.org/zh/a?x=ok&y=yes",
        "./config/dev.yaml",
        "/etc/example.conf",
        "../data/example.csv",
        "API / SDK",
        "样例文件.tar.gz",
        "if ready: print('ok')",
        "a < b && b > c",
        "SELECT name FROM samples",
        "中文与 English 混排",
        "限流与回退：请求失败后记录事件并隔离异常来源，核实依赖状态后再次提交，避免重复处理。",
        "对象存储\n 本地缓存",
        "关键路径\t接口定义",
        "file:///tmp/demo",
        "C++ / C#",
        "α → β → γ",
        "示例：=SUM(A:A)",
        "多层列表 · 设备 / 控制器 / 接口",
    ],
)
def test_passive(tmp_path, value):
    draft = plan(sample([value]))
    dest = tmp_path / "out.pptx"
    presentation.compose(dest, draft, [])
    presentation.check(tmp_path, draft, False)
    assert draft["deck"]["pages"][0]["points"][0] in [
        s.text for s in Presentation(dest).slides[1].shapes if s.has_text_frame
    ]


@pytest.mark.parametrize("total", [4, 5, 6, 8, 10, 12, 16])
def test_pages(tmp_path, total):
    d = sample(
        [
            "采集输入",
            "检查本地代理与接口可用状态，确认数据归属并核对来源文件的内容完整性。",
            "复核",
            "交付",
            "归档",
        ],
        "process",
        total,
    )
    d["title"] = "边缘计算系统的配置、运行、监控与日常维护技术介绍及工程案例拆解与常见问题答疑"
    d["pages"][0]["title"] = d["title"]
    draft = plan(d, total)
    assert layout.fits(draft["deck"])
    presentation.compose(tmp_path / "out.pptx", draft, [])
    presentation.check(tmp_path, draft, False)


@pytest.mark.parametrize(
    "bad",
    [
        "\x00",
        "\x01",
        "\x0b",
        "\u202e",
        "\u2066",
        "已生成文件",
        "下载链接",
        "已成功生成",
        "实际增长999%",
    ],
)
def test_unsafe(bad):
    with pytest.raises(Reject):
        plan(sample(["异常" + bad]))


def test_fenced():
    raw = "\x60\x60\x60json\n" + json.dumps(sample(["要点"])) + "\n\x60\x60\x60"
    assert slides.checked(raw, {"intent": "generate"}, [], "")["deck"]["pages"]


def test_overflow():
    assert not layout.fits(sample(["内容说明" * 90] * 5))


@pytest.mark.parametrize(
    "change",
    [{"tool": "exec"}, {"path": "../x"}, {"sources": [1]}, {"kind": "chart"}, {"points": []}],
)
def test_structure(change):
    d = sample(["检查"])
    d["pages"][0].update(change)
    with pytest.raises(Reject):
        plan(d)


def test_passive_document(tmp_path):
    from openpyxl import load_workbook

    from app.office import planner, rendering

    spec = {
        "intent": "generate",
        "inputs": [],
        "formats": ["docx", "pdf"],
        "steps": ["report.build", "word.write", "pdf.write"],
    }
    text = "使用 TCP/IP 同步至 /var/data。示例 https://intranet.example/path 。"
    body = planner.checked(
        spec | {"title": "技术手册" * 22, "paragraphs": [text * 22 + "\n结束"]}, spec
    )
    assert body.paragraphs == [text * 22, "结束"]
    rendering.pdf(tmp_path / "out.pdf", body.title, body.paragraphs)
    rendering.answer_book(tmp_path / "out.xlsx", ["=SUM(A:A)", text])
    book = load_workbook(tmp_path / "out.xlsx")
    assert book.active["A1"].data_type == "s" and not book.active["A2"].hyperlink
    book.close()
