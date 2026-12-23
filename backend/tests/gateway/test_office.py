import hashlib
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import ApiRequestLog, Conversation, OfficeFile, OfficeJob
from app.office import service, storage, tools

from .test_access import login
from .test_attachments import ROOT
from .test_conversations import api, ask, send

O = ROOT + "office/"
J = O + "jobs"


def payload(cid, **params):
    return {
        "conversation_id": cid,
        "submission_id": str(uuid4()),
        "tool": "sample.pdf",
        "params": params,
    }


def get(c, jid):
    r = c.get(J + "/" + jid)
    assert r.status_code == 200, r.text
    return r.json()


def wait(c, r, state="succeeded"):
    assert r.status_code in (200, 202), r.text
    for _ in range(200):
        d = get(c, r.json()["id"])
        if d["status"] == state:
            return d
        if d["status"] in ("failed", "cancelled", "succeeded"):
            break
        time.sleep(0.05)
    pytest.fail(str(d))


def link(f):
    return O + "files/" + f["id"] + "/download"


def keep(c, cid, data, name="book.pdf"):
    return c.post(
        O + "originals",
        params={"conversation_id": cid, "submission_id": str(uuid4())},
        headers={"Content-Type": "application/octet-stream", "X-File-Name": name},
        content=data,
    )


def chat(db, uid):
    with Session(db) as s, s.begin():
        x = Conversation(user_id=uid, title="office")
        s.add(x)
        s.flush()
        return str(x.id)


@pytest.fixture
def office(lab, monkeypatch, tmp_path):
    db, rt = lab
    monkeypatch.setenv("HX_CONVERSATION_DIR", str(tmp_path))
    c, uid, _, _ = login(db, "employee")
    with closing(c):
        yield c, chat(db, uid), uid, db, rt.office
        for _ in range(220):
            if not rt.office.running and not rt.office.waiting:
                break
            time.sleep(0.05)
        assert not rt.office.running and not rt.office.waiting


def test_download_version_private_original(office):
    c, cid, uid, db, _ = office
    d = wait(c, c.post(J, json=payload(cid, pages=2)))
    assert d["progress"] == 100 and d["request_ids"] == []
    f = d["files"][0]
    resp = c.get(link(f))
    assert resp.headers["content-type"] == "application/pdf"
    data = resp.content
    assert data.startswith(b"%PDF") and hashlib.sha256(data).hexdigest() == f["sha256"]
    original = wait(c, keep(c, cid, data))["files"][0]
    assert original["kind"] == "original"
    d2 = wait(c, c.post(J, json=payload(cid, source_id=original["id"], previous_id=f["id"])))
    v = d2["files"][0]
    assert v["parent_id"] == f["id"] and v["version"] == 2 and v["series_id"] == f["series_id"]
    assert c.get(link(original)).content == c.get(link(f)).content == data
    assert c.get(link(v)).content != data
    assert c.post(J, json=payload(cid, previous_id=f["id"])).status_code == 409
    with Session(db) as s:
        assert not s.scalar(select(ApiRequestLog).filter_by(user_id=uid))
    assert api(c, "delete", id=cid).is_success
    for obj in (original, f, v):
        assert c.get(link(obj)).status_code == 404
        assert not storage.path(obj["kind"], UUID(obj["id"])).exists()
    with Session(db) as s:
        assert not s.get(OfficeFile, UUID(v["id"])) and not s.get(OfficeJob, UUID(d["id"]))


def test_idempotent_chat(office):
    c, _, uid, db, _ = office
    a = send(c, ask("office"))
    assert "[DONE]" in a.text
    cid = a.headers["x-conversation-id"]
    body = payload(cid)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: c.post(J, json=body), range(2)))
    assert sorted(r.status_code for r in results) == [200, 202]
    assert len({r.json()["id"] for r in results}) == 1
    wait(c, results[0])
    body["params"]["pages"] = 2
    assert c.post(J, json=body).status_code == 409
    assert len(c.get(J, params={"conversation_id": cid}).json()["items"]) == 1
    with Session(db) as s:
        assert s.scalar(select(func.count()).select_from(ApiRequestLog).filter_by(user_id=uid)) == 1
    assert "[DONE]" in send(c, ask("again", cid)).text


@pytest.mark.parametrize("role", ["employee", "admin"])
def test_not_shared(office, role):
    c, cid, uid, db, _ = office
    d = wait(c, c.post(J, json=payload(cid)))
    f = d["files"][0]
    x, u, _, _ = login(db, role)
    with closing(x):
        assert x.get(link(f)).status_code == 404
        assert x.get(J + "/" + d["id"]).status_code == 404
        assert x.post(J + "/" + d["id"] + "/cancel").status_code == 404
        assert x.get(J, params={"conversation_id": cid}).status_code == 404
        assert x.post(J, json=payload(cid)).status_code == 404
        assert x.post(J, json=payload(chat(db, u), source_id=f["id"])).status_code == 404
    assert c.post(J, json=payload(chat(db, uid), previous_id=f["id"])).status_code == 404
    assert c.post(J, json=payload(cid), headers={"X-CSRF-Token": "invalid"}).status_code == 403
    assert c.get(link(f), headers={"Origin": "https://example.invalid"}).status_code == 403


def test_reject_corrupt_and_cleanup(office):
    c, cid, *_ = office
    assert c.post(J, json=payload(cid, pages=3)).status_code == 422
    assert c.post(J, json=payload(cid, command="bad")).status_code == 422
    assert keep(c, cid, b"bad", "../test.pdf").status_code >= 400
    assert wait(c, keep(c, cid, b"%PDF-bad"), "failed")["error"] == "invalid_original"
    f = wait(c, c.post(J, json=payload(cid)))["files"][0]
    p = storage.path("result", UUID(f["id"]))
    p.write_bytes(b"x" * p.stat().st_size)
    assert c.get(link(f)).status_code == 410
    assert not list(storage.directory("tmp").iterdir())


def test_running_and_queued_cancellation(office, monkeypatch):
    c, cid, _, _, rt = office
    started = Event()
    original = tools.run

    def slow(work):
        started.set()
        work.cancel.wait(7)
        original(work)

    monkeypatch.setattr(tools, "run", slow)
    r = c.post(J, json=payload(cid))
    assert started.wait(5)
    pending = [c.post(J, json=payload(cid)) for _ in range(4)]
    assert len(rt.running) == 1 and len(rt.waiting) == 4
    assert "[DONE]" in send(c, ask()).text
    assert len(rt.running) == 1 and len(rt.waiting) == 4
    assert c.post(J, json=payload(cid)).status_code == 429
    for item in [*pending, r]:
        stop = J + "/" + item.json()["id"] + "/cancel"
        assert c.post(stop).is_success
        assert not wait(c, item, "cancelled")["files"]
        assert c.post(stop).json()["status"] == "cancelled"
    assert "[DONE]" in send(c, ask()).text


def test_queue_timeout_and_delete_running(office, monkeypatch):
    c, cid, _, _, rt = office
    monkeypatch.setattr(rt.limits, "wait_seconds", 0.2)
    original = tools.run

    def slow(work):
        work.cancel.wait(8)
        original(work)

    monkeypatch.setattr(tools, "run", slow)
    a = c.post(J, json=payload(cid))
    wait(c, a, "running")
    assert wait(c, c.post(J, json=payload(cid)), "failed")["error"] == "queue_timeout"
    assert api(c, "delete", id=cid).is_success
    assert c.get(J + "/" + a.json()["id"]).status_code == 404


def test_child_deadline(office, monkeypatch):
    c, cid, _, _, rt = office
    monkeypatch.setattr(rt.limits, "seconds", 0.001)
    d = wait(c, c.post(J, json=payload(cid)), "failed")
    assert d["error"] == "task_timeout" and not d["files"]
    assert not list(storage.directory("result").iterdir())


def test_cancel_reaps_real_worker(office):
    stage = storage.path("tmp", uuid4())
    stop = Event()

    def signal(value):
        if value == 40:
            stop.set()

    with pytest.raises(service.Reject) as error:
        tools.run(
            tools.Work(
                "sample.pdf", tools.Context(stage, {"pages": 1}, None), stop, 10, 512 << 20, signal
            )
        )
    assert error.value.code == "cancelled"
    assert storage.cleanup([("tmp", UUID(stage.name))])


def test_restart_sweep(office):
    c, cid, _, db, _ = office
    row = wait(c, c.post(J, json=payload(cid)))
    tmp = storage.path("tmp", uuid4())
    orphan = storage.path("original", uuid4())
    for path in (tmp, orphan):
        path.write_bytes(b"partial")
    ids = [uuid4(), uuid4()]
    with Session(db) as s, s.begin():
        for i, state in zip(ids, ["running", "queued"], strict=True):
            s.add(
                OfficeJob(
                    id=i,
                    conversation_id=UUID(cid),
                    session_id=uuid4(),
                    submission_id=uuid4(),
                    tool="sample.pdf",
                    status=state,
                    params={"reserve": 123},
                )
            )
    service.recover(db)
    service.recover(db)
    assert not tmp.exists() and not orphan.exists()
    assert c.get(link(row["files"][0])).is_success
    for i in ids:
        j = get(c, str(i))
        assert j["status"] == "failed" and j["error"] == "interrupted" and not j["files"]


def test_storage_quota(office, monkeypatch):
    c, cid, uid, db, _ = office
    monkeypatch.setitem(storage.LIMIT, "history_user_bytes", 65535)
    assert c.post(J, json=payload(cid)).status_code == 413
    with Session(db) as s:
        assert storage.usage(s, uid)[1] == 0


def test_docx_and_untrusted_relationship(office):
    import io
    import zipfile

    c, cid, *_ = office

    def doc(target):
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, "w") as z:
            z.writestr(
                "[Content_Types].xml",
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
            )
            z.writestr(
                "_rels/.rels",
                f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="{target}"/></Relationships>',
            )
            z.writestr(
                "word/document.xml",
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Hello</w:t></w:r></w:p></w:body></w:document>',
            )
        return raw.getvalue()

    data = doc("word/document.xml")
    f = wait(c, keep(c, cid, data, "test.docx"))["files"][0]
    assert c.get(link(f)).content == data
    for target in ("https://example.invalid/asset", "../word/document.xml"):
        assert (
            wait(c, keep(c, cid, doc(target), "test.docx"), "failed")["error"] == "invalid_original"
        )


def test_ledger_owner(office):
    c, cid, _uid, db, _ = office
    a = send(c, ask("reference"))
    rid = UUID(a.headers["x-request-id"])
    jid = uuid4()
    with Session(db) as s, s.begin():
        s.add(
            OfficeJob(
                id=jid,
                conversation_id=UUID(cid),
                session_id=uuid4(),
                submission_id=uuid4(),
                tool="sample.pdf",
                status="running",
                params={"reserve": 123},
            )
        )
        s.flush()
        service.link_request(s, jid, rid)
        service.link_request(s, jid, rid)
        with pytest.raises(service.Reject):
            service.link_request(s, jid, uuid4())
        assert s.get(OfficeJob, jid).request_ids == [rid]
    service.settle(db, jid, "cancelled")
    assert get(c, str(jid))["request_ids"] == [str(rid)]


def test_browser_read_origin(office):
    c, cid, *_ = office
    d = wait(c, c.post(J, json=payload(cid)))
    del c.headers["Origin"]
    url = link(d["files"][0])
    assert c.get(url).status_code == 403
    assert c.get(url, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert c.get(url, headers={"Sec-Fetch-Site": "same-origin"}).content.startswith(b"%PDF")
    assert (
        c.post(J, json=payload(cid), headers={"Sec-Fetch-Site": "same-origin"}).status_code == 403
    )


def test_revoked_session_discards_output(office, monkeypatch):
    c, cid, _, db, rt = office
    from app.control.shared import now
    from app.db.models import UserSession

    started = Event()

    def slow(work):
        started.set()
        work.cancel.wait(8)
        raise service.Reject(409, "cancelled" if work.cancel.is_set() else "did_not_cancel")

    monkeypatch.setattr(tools, "run", slow)
    a = c.post(J, json=payload(cid))
    assert started.wait(4)
    b = c.post(J, json=payload(cid))
    ids = [UUID(x.json()["id"]) for x in (a, b)]
    with Session(db) as s, s.begin():
        s.get(UserSession, s.get(OfficeJob, ids[0]).session_id).revoked_at = now()
    for _ in range(100):
        if not rt.running and not rt.waiting:
            break
        time.sleep(0.05)
    with Session(db) as s:
        assert [s.get(OfficeJob, i).status for i in ids] == ["cancelled", "cancelled"]
    assert not list(storage.directory("tmp").iterdir())


def test_memory_guard_real_process(office):

    key = uuid4()
    stage = storage.path("tmp", key)
    try:
        with pytest.raises(service.Reject) as e:
            tools.run(
                tools.Work(
                    "sample.pdf",
                    tools.Context(stage, {"pages": 1}, None),
                    Event(),
                    10,
                    1,
                    lambda value: None,
                )
            )
        assert e.value.code == "memory_limit"
    finally:
        assert storage.cleanup([("tmp", key)])


def test_publication_cancel_rollback(office, monkeypatch):
    c, cid, _, _db, rt = office
    publish = storage.publish

    def stop(stage, kind, key):
        result = publish(stage, kind, key)
        next(iter(rt.running.values())).stop.set()
        return result

    monkeypatch.setattr(storage, "publish", stop)
    d = wait(c, c.post(J, json=payload(cid)), "cancelled")
    assert not d["files"] and not list(storage.directory("result").iterdir())
    assert d["cancelled_at"] and d["finished_at"]
