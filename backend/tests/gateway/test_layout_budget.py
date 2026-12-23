import json

import pytest

from app.gateway.mock import controls
from app.office import planner

from .test_office import office as office_fixture
from .test_planning import result, submit

office = office_fixture


@pytest.mark.parametrize("shrink", [True, False])
def test_one_pass(office, monkeypatch, shrink):
    c, cid, *_ = office
    original = planner.infer
    calls = []

    async def observe(entry, body, deadline):
        calls.append(body)
        text = (
            "核对输入参数、审批流程和交接事项。"
            if shrink and len(calls) == 2
            else "检查输入参数和交接前现场工作条件。" * 19
        )
        plan = {
            "title": "工作培训",
            "style": "培训",
            "audience": "员工",
            "pages": [
                {"title": title, "kind": kind, "points": [text] * 3}
                for title, kind in zip(
                    ["工作安排", "实施", "总结"], ["point", "point", "summary"], strict=True
                )
            ],
        }
        monkeypatch.setattr(controls, "office_reply", json.dumps(plan, ensure_ascii=False))
        return await original(entry, body, deadline)

    monkeypatch.setattr(planner, "infer", observe)
    job = result(
        c,
        submit(c, cid, "制作一份4页培训ppt，同时给一份参考讲稿", []),
        "succeeded" if shrink else "failed",
    )
    assert len(calls) == len(job["request_ids"]) == 2
    assert len(job["files"]) == (2 if shrink else 0)
