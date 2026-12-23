import time
from contextlib import closing
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import ApiRequestLog, UsageDaily
from app.db.models import ConversationAttachment as Asset
from app.db.models import ConversationMessage as Msg
from app.gateway import history
from app.gateway.mock import controls

from .support import LLM
from .test_access import login
from .test_attachments import ROOT, put

URL = ROOT + "chat/completions"


def ask(q="员工手册", cid=None):
    meta = {"submission": str(uuid4())}
    if cid:
        meta.update(id=cid)
    return {
        "model": LLM,
        "stream": True,
        "messages": [{"role": "user", "content": q}],
        "thread": meta,
    }


def api(c, act="list", **kw):
    return c.post(ROOT + "conversations", json=dict(action=act, **kw))


def send(c, p):
    if "attachments" not in p:
        return c.post(URL, json=p)
    result = c.post(ROOT + "context", json=p)
    if not result.is_success:
        return result
    task = result.json()
    for step in range(task["requests"]):
        r = c.post(
            URL,
            json={
                "model": LLM,
                "analysis_id": task["analysis_id"],
                "step": step,
                "confirmed": True,
            },
        )
        if not r.is_success:
            return r
        assert "[DONE]" in r.text, r.text[-120:]
    return r


def test_thread_history(inference):
    _, db, *_ = inference
    c, uid, *_ = login(db, "employee")
    with closing(c):
        p = ask()
        r = send(c, p)
        cid = r.headers["x-conversation-id"]
        assert send(c, p).status_code == 409
        assert api(c).json()["items"][0]["title"] == "员工手册"
        assert api(c, "rename", id=cid, title="新名称").is_success
        assert api(c, search="员工").json()["items"] == []
        assert api(c, search="名称").json()["items"][0]["id"] == cid
        before = api(c, "open", id=cid).json()
        assert [m["status"] for m in before["messages"]] == ["sent", "completed"]
        assert before["messages"][1]["body"].startswith("华a")
        r = send(c, ask("继续说", cid))
        assert r.headers["x-conversation-id"] == cid
        assert len(api(c, "open", id=cid).json()["messages"]) == 4
        assert api(c, "delete", id=cid).is_success
        assert api(c, "open", id=cid).status_code == 404
        with Session(db) as s:
            assert not s.scalar(select(Msg.id).filter_by(conversation_id=UUID(cid)))
            assert s.scalar(select(func.sum(UsageDaily.request_count)).filter_by(user_id=uid)) == 2
            assert (
                len(
                    s.scalars(
                        select(ApiRequestLog).filter_by(user_id=uid, status="succeeded")
                    ).all()
                )
                == 2
            )


@pytest.mark.parametrize("role", ["admin", "employee"])
def test_owner_and_reuse(inference, role, tmp_path, monkeypatch):
    _, db, *_ = inference
    monkeypatch.setenv("HX_CONVERSATION_DIR", str(tmp_path))
    c, *_ = login(db, "employee")
    other, *_ = login(db, role)
    with closing(c), closing(other):
        f = put(c, ("合成指南" * 3000 + "补贴 87 元").encode()).json()
        p = ask("这是什么文档？") | {"attachments": [{"id": f["id"]}]}
        r = send(c, p)
        cid = r.headers["x-conversation-id"]
        item = api(c, "open", id=cid).json()["files"][0]
        aid = item["id"]
        assert item["available"] and r.headers["x-bound-files"] == aid
        assert c.delete(ROOT + "files/" + f["id"]).status_code == 404
        assert api(other).json()["items"] == []
        for action in ("open", "rename", "delete"):
            assert api(other, action, id=cid, title="越权").status_code == 404
        more = ask("补贴多少", cid) | {"attachments": [{"id": aid}]}
        assert send(other, more).status_code == 404
        new = send(c, ask("无附件")).headers["x-conversation-id"]
        assert send(c, ask("补贴多少", new) | {"attachments": [{"id": aid}]}).status_code == 410
        assert send(c, more).is_success
        assert len(api(c, "open", id=cid).json()["messages"]) == 4
        file = history.path(UUID(aid))
        assert file.is_file()
        file.write_bytes(b"bad")
        assert not api(c, "open", id=cid).json()["files"][0]["available"]
        assert send(c, ask("继续", cid) | {"attachments": [{"id": aid}]}).status_code == 410
        assert api(c, "delete", id=cid).is_success
        assert not file.exists()
        with Session(db) as s:
            assert not s.get(Asset, UUID(aid))


@pytest.mark.parametrize("mode", ["break", "error_stream", "5xx"])
def test_partial_answer(inference, mode):
    _, db, *_ = inference
    c, *_ = login(db, "employee")
    with closing(c):
        controls.mode = mode
        r = send(c, ask())
        assert "[DONE]" not in r.text
        a = api(c, "open", id=r.headers["x-conversation-id"]).json()["messages"][1]
        assert a["status"] == "incomplete"
        if mode != "5xx":
            assert a["body"] == "华a"


def test_stop(inference):
    _, db, *_ = inference
    c, *_ = login(db, "employee")
    with closing(c):
        controls.delay = 2
        with c.stream("POST", URL, json=ask()) as r:
            cid = r.headers["x-conversation-id"]
            for line in r.iter_lines():
                if "华a" in line:
                    break
        for _ in range(30):
            a = api(c, "open", id=cid).json()["messages"][1]
            if a["status"] != "generating":
                break
            time.sleep(0.05)
        assert a["status"] == "stopped" and a["body"] == "华a"


def test_file_quota_and_recovery(inference, monkeypatch, tmp_path):
    _, db, *_ = inference
    monkeypatch.setenv("HX_CONVERSATION_DIR", str(tmp_path))
    c, *_ = login(db, "employee")
    with closing(c):
        file = put(c, b"abc").json()
        p = ask() | {"attachments": [{"id": file["id"]}]}
        with monkeypatch.context() as m:
            m.setitem(history.LIMIT, "history_user_bytes", 1)
            assert send(c, p).status_code == 413
        assert not api(c).json()["items"]
        assert not list(tmp_path.iterdir())
        assert send(c, p).is_success


def test_summary_history(inference, tmp_path, monkeypatch):
    _, db, *_ = inference
    monkeypatch.setenv("HX_CONVERSATION_DIR", str(tmp_path))
    c, *_ = login(db, "employee")
    with closing(c):
        f = put(c, ("销售计划共计二十件。" * 930).encode()).json()
        r = send(c, ask("总结全文") | {"attachments": [{"id": f["id"]}]})
        m = api(c, "open", id=r.headers["x-conversation-id"]).json()["messages"]
        assert (
            len(m) == 2
            and m[1]["status"] == "completed"
            and len(m[1]["details"]["requests"]) >= 3
            and m[1]["details"]["batches"] == len(m[1]["details"]["requests"]) - 1
            and m[1]["details"]["prior"] > 0
        )


def test_long_memory_window(inference):
    _, db, *_ = inference
    c, uid, *_ = login(db, "employee")
    with closing(c):
        with Session(db) as s, s.begin():
            chat = history.Chat(user_id=uid, title="窗口测试")
            s.add(chat)
            s.flush()
            cid = chat.id
            for i in range(16):
                sub = uuid4()
                for j in range(2):
                    question = ("津贴标准" if i == 1 else "日程") + str(i)
                    s.add(
                        Msg(
                            conversation_id=cid,
                            position=2 * i + j + 1,
                            submission_id=sub,
                            request_id=uuid4(),
                            role="assistant" if j else "user",
                            status="completed" if j else "sent",
                            body="长回复" * 1700 if j else question,
                            details={},
                        )
                    )
            s.flush()
            pos, window = history.memory(s, cid, "津贴标准是多少")
            assert pos == 32 and len(window) == 18
            assert window[0]["content"] == "津贴标准1" and window[-2]["content"] == "日程15"
        r = send(c, ask("津贴标准是多少", str(cid)))
        assert r.is_success and int(r.headers["x-history-omitted"]) > 7
        rows = api(c, "open", id=str(cid)).json()["messages"]
        assert len(rows) == 34 and rows[-2]["body"] == "津贴标准是多少"
        assert rows[0]["body"] == "日程0" and rows[-1]["status"] == "completed"


def test_duplicate_submit_race(inference):
    from concurrent.futures import ThreadPoolExecutor

    _, db, *_ = inference
    c, _uid, *_ = login(db, "employee")
    with closing(c), ThreadPoolExecutor(max_workers=2) as pool:
        p = ask()
        controls.delay = 0.3
        closed = controls.closed
        results = list(pool.map(lambda _: send(c, p), range(2)))
        assert sum(r.is_success for r in results) == 1
        assert controls.closed == closed + 1
        assert len(api(c).json()["items"]) == 1
        with Session(db) as s:
            assert (
                len(
                    s.scalars(
                        select(Msg).filter_by(submission_id=UUID(p["thread"]["submission"]))
                    ).all()
                )
                == 2
            )


def test_no_unregistered_messages(inference):
    _, db, *_ = inference
    c, *_ = login(db, "employee")
    with closing(c):
        p = ask("过长" * 11000)
        assert send(c, p).status_code == 413
        assert api(c).json()["items"] == []
        p = ask("请说明")
        p["messages"].insert(0, {"role": "assistant", "content": "不可信"})
        assert send(c, p).status_code == 400
        assert api(c).json()["items"] == []
