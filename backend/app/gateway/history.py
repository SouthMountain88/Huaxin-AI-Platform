"""Private conversation state. Only the active employee's workspace can use these IDs."""

import hashlib
import json
import os
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.control.shared import now
from app.db.models import Conversation as Chat
from app.db.models import ConversationAttachment as File
from app.db.models import ConversationMessage as Message
from app.db.models import OfficeFile, OfficeJob
from app.office import storage

from .documents import SHRINK, keywords
from .extract import LIMIT
from .protocol import Reject, prepare, require, valid_text


def identifier(value):
    try:
        require(isinstance(value, str))
        return UUID(value)
    except ValueError:
        raise Reject(400, "invalid_request") from None


def own(db, uid, cid, lock=False):
    q = select(Chat).filter_by(id=cid, user_id=uid)
    chat = db.scalar(q.with_for_update() if lock else q)
    require(chat, "conversation_missing", 404)
    return chat


def private():
    folder = (
        "test-private-conversations" if os.getenv("HX_ENV") == "test" else "private-conversations"
    )
    fallback = Path(__file__).resolve().parents[3] / ".local" / folder
    root = Path(os.environ.get("HX_CONVERSATION_DIR", fallback))
    require(
        root.is_absolute() and not root.is_symlink() and not root.is_junction(),
        "storage_unavailable",
        503,
    )
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    return root


def path(key):
    return private() / (key.hex + ".json")


def load_file(asset):
    try:
        f = path(asset.id)
        require(
            not f.is_symlink() and f.stat().st_size == asset.stored_bytes, "attachment_missing", 410
        )
        raw = f.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == asset.checksum, "attachment_missing", 410)
        return json.loads(raw)
    except (OSError, ValueError):
        raise Reject(410, "attachment_missing") from None


def summary(c):
    return {"id": str(c.id), "title": c.title, "updated": c.updated_at.isoformat()}


def manage(rt, owner, data):
    uid = owner[0]
    action = data.get("action")
    with Session(rt.engine) as db, db.begin():
        if action == "office":
            from app.office.routing import route

            title = data.get("text")
            require(valid_text(title) and len(title) <= 1600 and "\x00" not in title)
            kind = route(title, bool(data.get("selected")))
            from app.office.followup import consultation, description

            if (
                kind == "chat"
                and not data.get("selected")
                and data.get("submission")
                and consultation(title.lower())
            ):
                from app.office.service import authorized

                authorized(db, owner)
                key = identifier(data["submission"])
                prior = db.scalar(select(Message).filter_by(submission_id=key, role="user"))
                if prior:
                    own(db, uid, prior.conversation_id)
                    require(
                        prior.body == title
                        and prior.details.get("capability")
                        and (not data.get("id") or identifier(data["id"]) == prior.conversation_id),
                        "submission_conflict",
                        409,
                    )
                    return {"route": "capability", "id": str(prior.conversation_id)}
                if data.get("id"):
                    c = own(db, uid, identifier(data["id"]), True)
                else:
                    c = Chat(user_id=uid, title=" ".join(title.split())[:60])
                    db.add(c)
                    db.flush()
                last = db.scalar(
                    select(Message)
                    .filter_by(conversation_id=c.id)
                    .order_by(Message.position.desc())
                    .limit(1)
                )
                require(not last or last.status != "generating", "conversation_busy", 409)
                offset = last.position if last else 0
                scheduler = getattr(rt, "office", None)
                reply = description(scheduler and not scheduler.closed)
                for i, (role, content) in enumerate([("user", title), ("assistant", reply)], 1):
                    db.add(
                        Message(
                            conversation_id=c.id,
                            position=offset + i,
                            role=role,
                            body=content,
                            status="sent" if i == 1 else "completed",
                            request_id=key,
                            submission_id=key,
                            details={"capability": True, "plan": {}, "files": []},
                        )
                    )
                c.updated_at = now()
                return {"route": "capability", "id": str(c.id)}
            if kind in ("chat", "analysis", "clarify") or data.get("id"):
                return {"route": kind}
            c = Chat(user_id=uid, title=" ".join(title.split())[:60])
            db.add(c)
            db.flush()
            return {"route": kind, "id": str(c.id)}
        if action == "list":
            search = data.get("search", "")
            require(type(search) is str and len(search) <= 96 and "\x00" not in search)
            q = select(Chat).filter_by(user_id=uid)
            if search.strip():
                q = q.where(Chat.title.icontains(search.strip(), autoescape=True))
            return {
                "items": [
                    summary(c)
                    for c in db.scalars(q.order_by(Chat.updated_at.desc(), Chat.id.desc()))
                ]
            }
        cid = identifier(data.get("id"))
        c = own(db, uid, cid, action != "open")
        if action == "preview":
            asset = db.scalar(
                select(File).filter_by(conversation_id=cid, id=identifier(data.get("file")))
            )
            require(asset, "attachment_missing", 404)
            item = load_file(asset)
            image = item.get("image") or item.get("preview")
            require(image, "attachment_missing", 410)
            return {"image": image}
        if action == "rename":
            title = data.get("title")
            require(valid_text(title) and len(title) <= 96 and "\x00" not in title)
            c.title = title.strip()
            c.updated_at = now()
            return summary(c)
        assets = list(
            db.scalars(
                select(File).filter_by(conversation_id=cid).order_by(File.created_at, File.id)
            )
        )
        if action == "delete":
            deleting = [a.id for a in assets]
            outputs = list(
                db.execute(
                    select(OfficeFile.kind, OfficeFile.id)
                    .join(OfficeJob)
                    .where(OfficeJob.conversation_id == cid)
                )
            )
            db.delete(c)
            db.flush()
        else:
            require(action == "open")
            files = []
            for a in assets:
                info = {"id": str(a.id), "name": a.name, "size": a.size, "available": True}
                try:
                    obj = load_file(a)
                    info.update(parts=[p[0] for p in obj["blocks"]], selected=obj.get("selected"))
                except Reject:
                    info.update(available=False, parts=[])
                files.append(info)
            items = [
                {
                    "role": m.role,
                    "body": m.body,
                    "status": m.status,
                    "created": m.created_at.isoformat(),
                    "request_id": str(m.request_id),
                    "details": m.details,
                }
                for m in db.scalars(
                    select(Message).filter_by(conversation_id=cid).order_by(Message.position)
                )
            ]
            return summary(c) | {"messages": items, "files": files}
    with rt.files.lock:
        for key, task in list(rt.files.tasks.items()):
            if getattr(task, "thread", None) and task.thread.cid == cid:
                rt.files.tasks.pop(key, None)
    failed = not storage.cleanup(outputs)
    for key in deleting:
        try:
            path(key).unlink(missing_ok=True)
        except OSError:
            failed = True
    return {"removed": True, "cleanup_pending": failed}


@dataclass
class Thread:
    submission: UUID
    cid: UUID | None
    question: str
    position: int = 0
    omitted: int = 0
    saved: dict = field(default_factory=dict)
    pending: dict = field(default_factory=dict)
    coverage: dict = field(default_factory=dict)


def memory(db, cid, q):
    # Bounded pairs, newest first. Include up to two older matching exchanges.
    rows = list(
        db.scalars(
            select(Message)
            .filter_by(conversation_id=cid)
            .order_by(Message.position.desc())
            .limit(80)
        )
    )
    require(not rows or rows[0].status != "generating", "conversation_busy", 409)
    pairs = [(u, a) for a, u in zip(rows[::2], rows[1::2]) if a.status == "completed"]
    terms = keywords(q[:240])

    def score(pair):
        sample = (pair[0].body[:800] + pair[1].body[:1000]).lower()
        return sum(len(t) for t in terms if t in sample)

    older = sorted((p for p in pairs[8:] if score(p)), key=score, reverse=True)[:2]
    selected = sorted(pairs[:8] + older, key=lambda p: p[0].position)
    return (rows[0].position if rows else 0), [
        {"role": m.role, "content": m.body} for pair in selected for m in pair
    ]


def resolve(engine, owner, body, store):
    meta = body.pop("thread")
    require(
        isinstance(meta, dict) and set(meta) <= {"id", "submission"} and body.get("stream") is True
    )
    msgs = body.get("messages")
    require(
        isinstance(msgs, list)
        and len(msgs) == 1
        and isinstance(msgs[0], dict)
        and msgs[0].get("role") == "user"
    )
    q = msgs[0].get("content")
    require(valid_text(q) and "\x00" not in q)
    t = Thread(
        identifier(meta.get("submission")), identifier(meta["id"]) if "id" in meta else None, q
    )
    refs = body.get("attachments", [])
    require(type(refs) is list and len(refs) <= LIMIT["count"])
    with Session(engine) as db:
        require(
            not db.scalar(select(Message.id).filter_by(submission_id=t.submission).limit(1)),
            "already_sent",
            409,
        )
        if t.cid:
            own(db, owner[0], t.cid)
            t.position, prior = memory(db, t.cid, q)
            t.omitted = t.position // 2 - len(prior) // 2
            body["messages"] = prior + msgs
        from app.office.followup import OFFICE, hint

        if not refs and OFFICE.search(q):
            from app.office.service import authorized

            scheduler = getattr(store, "office_scheduler", None)
            authorized(db, owner)
            body["messages"].insert(
                0, {"role": "system", "content": hint(scheduler and not scheduler.closed)}
            )
        for ref in refs:
            require(type(ref) is dict and isinstance(ref.get("id"), str))
            key = ref["id"]
            if len(key) == 36:
                require(t.cid, "attachment_missing", 410)
                a = db.scalar(select(File).filter_by(conversation_id=t.cid, id=identifier(key)))
                require(a, "attachment_missing", 410)
                t.saved[key] = load_file(a) | {"name": a.name, "size": a.size}
            else:
                item = store.find(owner, key)
                require("blocks" in item, "attachment_unavailable", 409)
                t.pending[key] = (uuid4(), item, ref.get("parts"))
    return t


def fit(data, t, spec, caps):
    prefix = int(data["messages"][0]["role"] == "system")
    while True:
        snap = {}
        try:
            prepare(spec, data, caps, "playground", False, snap)
            if len(data["messages"]) == 1 + prefix or snap["max_tokens"] >= min(
                512, caps["max_output_tokens"], data.get("max_tokens", 512)
            ):
                return snap | {"history_omitted": t.omitted}
        except Reject as exc:
            if exc.code not in SHRINK or len(data["messages"]) == 1 + prefix:
                raise
        del data["messages"][prefix : prefix + 2]
        t.omitted += 1


def persist(db, c, m, t):
    if not t.pending:
        return
    # Single bounded critical section for allocation across all accounts.
    db.execute(text("SELECT pg_advisory_xact_lock(1050319)"))
    total, mine = db.execute(
        select(
            func.sum(File.stored_bytes),
            func.sum(File.stored_bytes).filter(Chat.user_id == c.user_id),
        ).join(Chat, File.conversation_id == Chat.id)
    ).one()
    used, owned = storage.usage(db, c.user_id)
    total = (total or 0) + used
    mine = (mine or 0) + owned
    size = 0
    for fid, item, parts in t.pending.values():
        require(not item["cancel"].is_set(), "attachment_expired", 404)
        raw = json.dumps(
            {
                "blocks": item["blocks"],
                "notes": item["notes"],
                "selected": parts,
                **{k: item[k] for k in ("image", "preview", "scans") if k in item},
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
        size += len(raw)
        require(
            (total or 0) + size <= LIMIT["history_global_bytes"]
            and (mine or 0) + size <= LIMIT["history_user_bytes"],
            "history_capacity",
            413,
        )
        p = path(fid)
        with p.open("xb") as f:
            f.write(raw)
        db.add(
            File(
                id=fid,
                conversation_id=c.id,
                message_id=m.id,
                name=item["name"],
                size=item["size"],
                stored_bytes=len(raw),
                checksum=hashlib.sha256(raw).hexdigest(),
            )
        )


def register(db, plan):
    t = plan.thread
    row = plan.row
    step = plan.analysis.cursor if plan.analysis else 0
    if t.cid:
        c = own(db, row.user_id, t.cid, True)
    else:
        c = Chat(
            id=uuid4(),
            user_id=row.user_id,
            title=" ".join(t.question.split())[:42],
            updated_at=now(),
        )
        db.add(c)
        db.flush()
        t.cid = c.id
    last = db.scalar(
        select(Message).filter_by(conversation_id=c.id).order_by(Message.position.desc()).limit(1)
    )
    if step:
        require(
            last and last.submission_id == t.submission and last.status == "incomplete",
            "analysis_conflict",
            409,
        )
        last.status = "generating"
        last.request_id = row.request_id
        last.details = last.details | {
            "requests": last.details["requests"] + [str(row.request_id)],
            "prior": plan.analysis.spent,
            "batches": step,
        }
    else:
        require(
            not db.scalar(select(Message.id).filter_by(submission_id=t.submission).limit(1)),
            "already_sent",
            409,
        )
        require(
            (last.position if last else 0) == t.position
            and (not last or last.status != "generating"),
            "conversation_busy",
            409,
        )
        base = {
            "conversation_id": c.id,
            "request_id": row.request_id,
            "submission_id": t.submission,
        }
        files = [
            {"id": str(fid), "name": item["name"], "size": item["size"]}
            for fid, item, _ in t.pending.values()
        ]
        m = Message(
            **base,
            position=t.position + 1,
            role="user",
            body=t.question,
            status="sent",
            details={"files": files, "plan": t.coverage, "omitted": t.omitted},
        )
        db.add(m)
        db.flush()
        persist(db, c, m, t)
        db.add(
            Message(
                **base,
                position=t.position + 2,
                role="assistant",
                body="",
                status="generating",
                details={"requests": [str(row.request_id)]},
            )
        )
    c.updated_at = now()


def commit(db, plan, store):
    t = plan.thread
    step = plan.analysis.cursor if plan.analysis else 0
    try:
        register(db, plan)
        db.commit()
    except Exception as exc:
        db.rollback()
        if not step:
            # Resolve an ambiguous COMMIT before unlinking any payload.
            for fid, _, _ in t.pending.values():
                if not db.get(File, fid):
                    with suppress(OSError):
                        path(fid).unlink(missing_ok=True)
        if isinstance(exc, Reject):
            raise
        if isinstance(exc, OSError):
            raise Reject(503, "storage_unavailable") from None
        raise
    if not step:
        with store.lock:
            for key in t.pending:
                store.items.pop(key, None)
            if plan.analysis:
                plan.analysis.keys.clear()


def finish(db, rid, status, answer):
    m = db.scalar(select(Message).filter_by(request_id=rid, role="assistant").with_for_update())
    if m is None:
        return
    body, reason, bill = answer or ("", None, {})
    m.body = body
    m.status = (
        "completed"
        if status == "succeeded" and reason == "stop" and body.strip()
        else "stopped"
        if status == "disconnected"
        else "incomplete"
    )
    m.details = m.details | {"bill": bill}
