"""No model response was retained in A1. All example responses here are synthetic."""

import json
from types import SimpleNamespace

import pytest

from app.gateway.protocol import Reject
from app.office import slides

TEXT = "根据这份天车文档，制作一份4页的ppt供新人培训展示学习"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (TEXT, 4),
        ("制作四页PPT", 4),
        ("输出 １６ 页的培训 PPT", 16),
        ("根据4页PDF，做一份培训PPT，共六页", 6),
        ("PPT 做十一页", 11),
        ("请把第4页移动到第6页", None),
        ("把第 4 页的内容生成 PPT", None),
        ("生成PPT，参考第4页", None),
        ("根据4页的文档做一份PPT", None),
    ],
)
def test_target(text, expected):
    assert slides.requested_total(text) == expected


@pytest.mark.parametrize("text", ["生成3页PPT", "制作17页PPT", "生成4页PPT，共6页"])
def test_invalid(text):
    with pytest.raises(Reject, match="invalid_page_request"):
        slides.requested_total(text)


def sample():
    return {
        "title": "天车培训",
        "audience": "新人",
        "style": "培训",
        "pages": [
            {"kind": kind, "title": title, "points": ["阅读检查要求"], "sources": [1]}
            for kind, title in zip(
                ("point", "point", "summary"), ("设备介绍", "安全操作", "总结"), strict=True
            )
        ],
    }


def test_prompt():
    params = {"intent": "rebuild", "slide_total": slides.requested_total(TEXT)}
    body = slides.prompt(params, SimpleNamespace(text=TEXT), ["资料"])
    system, msg = [x["content"] for x in body["messages"]]
    assert "pages 必须恰好有3项" in system and "封面" in system
    req = json.loads(msg)
    assert req["instruction"] == TEXT and req["body_slides"] == 3 and req["total_slides"] == 4
    assert len(slides.checked(json.dumps(sample()), params, ["资料"], TEXT)["deck"]["pages"]) == 3


@pytest.mark.parametrize(
    ("defect", "code", "field"),
    [
        ("extra", "invalid_slide_plan", "unknown"),
        ("source", "invalid_slide_plan", "coverage"),
        ("number", "invalid_slide_content", "unsupported_number"),
        ("point", "invalid_slide_plan", "points"),
        ("ending", "invalid_slide_plan", "last.kind"),
        ("count", "slide_page_count", "pages.length"),
        ("short", "slide_page_count", "pages.length"),
        ("syntax", "invalid_slide_plan", "json.structure"),
    ],
)
def test_diagnosis(defect, code, field):
    d = sample()
    if defect == "extra":
        d["private_material"] = "x"
    if defect == "source":
        d["pages"][0]["sources"] = [2]
    if defect == "number":
        d["pages"][1]["points"] = ["速度997"]
    if defect == "point":
        d["pages"][2]["points"] = ["匿名" * 22]
    if defect == "ending":
        d["pages"][-1]["kind"] = "point"
    if defect == "count":
        d["pages"].insert(1, d["pages"][0] | {"title": "始发"})
    if defect == "short":
        d["pages"].pop(0)
    with pytest.raises(Reject) as exc:
        slides.checked(
            "{" if defect == "syntax" else json.dumps(d),
            {"intent": "rebuild", "slide_total": 4},
            ["资料"],
            TEXT,
        )
    assert exc.value.code == code and field in exc.value.layer
    assert "private_material" not in exc.value.layer and "匿名" not in exc.value.layer
