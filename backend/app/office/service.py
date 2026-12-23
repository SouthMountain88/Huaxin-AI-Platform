"""One office scheduler per existing, leased Gateway. PostgreSQL is the durable record."""

import asyncio
import hashlib
import logging
from dataclasses import dataclass, field
from datetime import timedelta
from threading import Event
from uuid import UUID, uuid4

from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.control.keys import grants
from app.control.shared import now
from app.core.config import get_settings
from app.db.models import Conversation as Chat
from app.db.models import ConversationMessage as Message
from app.db.models import OfficeFile as File
from app.db.models import OfficeJob as Job
from app.db.models import (
    User,
    UserSession,
)
from app.gateway.history import own
from app.gateway.protocol import Reject, require

from . import storage, tools

logger = logging.getLogger(__name__)


class Limits(BaseModel, extra="forbid"):
    parallel: int = Field(default=1, ge=1, le=4)
    per_user: int = Field(default=1, ge=1, le=4)
    waiting: int = Field(default=4, ge=0, le=16)
    wait_seconds: float = Field(default=30, gt=0, le=120)
    seconds: float = Field(default=240, gt=0, le=240)
    memory_mb: int = Field(default=512, ge=32, le=1024)


@dataclass
class Entry:
    id: UUID
    uid: UUID
    cid: UUID
    stage: UUID
    stop: Event = field(default_factory=Event)
    timer: asyncio.TimerHandle | None = None
    live: object | None = field(default=None, repr=False)


def authorized(db, owner):
    uid, sid = owner
    s = db.get(UserSession, sid)
    u = db.get(User, uid)
    at = now()
    require(
        s
        and u
        and s.user_id == uid
        and not s.revoked_at
        and s.expires_at > at
        and (
            (s.expires_at - s.created_at > timedelta(days=1))
            or (s.last_seen_at > at - timedelta(minutes=get_settings().idle_minutes))
        )
        and not (u.deleted_at or u.disabled_at or u.must_change_password)
        and "qwen3.8-27b" in grants(db, uid),
        "session_expired",
        403,
    )


def find_file(db, uid, fid, cid=None):
    q = (
        select(File)
        .join(Job)
        .join(Chat)
        .where(File.id == fid, Chat.user_id == uid, Job.status == "succeeded")
    )
    if cid:
        q = q.where(Chat.id == cid)
    obj = db.scalar(q)
    require(obj, "file_missing", 404)
    return obj


def find_job(db, uid, jid, lock=False):
    q = select(Job).join(Chat).where(Job.id == jid, Chat.user_id == uid)
    job = db.scalar(q.with_for_update(of=Job) if lock else q)
    require(job, "job_missing", 404)
    return job


def parent(db, uid, cid, params):
    if not params.get("previous_id"):
        return None
    obj = find_file(db, uid, UUID(params["previous_id"]), cid)
    require(obj.kind == "result", "invalid_base", 409)
    require(
        not db.scalar(
            select(File.id).where(File.series_id == obj.series_id, File.version > obj.version)
        ),
        "obsolete_version",
        409,
    )
    storage.check(obj)
    return obj


def terminal(job, status, error=None):
    job.status = status
    job.error = error
    job.finished_at = now()
    if status == "succeeded":
        job.progress = 100
    if status == "cancelled":
        job.cancelled_at = job.finished_at


def link_request(db, job_id, request_id):
    """Internal only. Attach a real Gateway ledger entry; never submit or settle it here."""
    from app.db.models import ApiRequestLog

    job = db.get(Job, job_id, with_for_update=True)
    require(job and job.status == "running", "inactive_job", 409)
    row = db.get(ApiRequestLog, request_id)
    require(
        row
        and row.channel == "playground"
        and row.user_id == db.get(Chat, job.conversation_id).user_id,
        "request_missing",
        404,
    )
    if request_id not in job.request_ids:
        require(len(job.request_ids) < 8, "request_limit", 409)
        job.request_ids = [*job.request_ids, request_id]


def recover(engine):
    with Session(engine) as db, db.begin():
        db.execute(
            update(Job)
            .where(Job.status.in_(("queued", "running")))
            .values(status="failed", error="interrupted", finished_at=now())
        )
        storage.sweep(db)


def register(engine, owner, cid, submission, mid, tool, params, available):
    uid, sid = owner
    with Session(engine) as db, db.begin():
        conversation = own(db, uid, cid, True)
        old = db.scalar(select(Job).filter_by(conversation_id=cid, submission_id=submission))
        if old:
            require(
                (tool, params, mid)
                == (
                    old.tool,
                    {k: v for k, v in old.params.items() if k not in ("receipts", "timeline")},
                    old.message_id,
                ),
                "submission_conflict",
                409,
            )
            return old.id, False
        authorized(db, owner)
        require(available, "office_queue_full", 429)
        if mid:
            require(
                db.scalar(select(Message.id).filter_by(id=mid, conversation_id=cid)),
                "message_missing",
                404,
            )
        if params.get("source_id"):
            find_file(db, uid, UUID(params["source_id"]), cid)
        prev = parent(db, uid, cid, params)
        if prev:
            require(
                prev.name.lower().endswith(
                    ".pptx"
                    if "pptx" in params.get("formats", [])
                    else ".docx"
                    if tool == "office.compose"
                    else ".pdf"
                ),
                "format_conflict",
                409,
            )
        storage.reserve(db, uid, params["reserve"])
        if params.get("instruction"):
            conversation.updated_at = now()
        j = Job(
            conversation_id=cid,
            submission_id=submission,
            session_id=sid,
            message_id=mid,
            tool=tool,
            params=params,
            status="queued",
        )
        db.add(j)
        db.flush()
        return j.id, True


def settle(engine, jid, error):
    with Session(engine) as db, db.begin():
        job = db.get(Job, jid, with_for_update=True)
        if job and job.status in ("queued", "running"):
            terminal(
                job,
                "cancelled" if error == "cancelled" else "failed",
                None if error == "cancelled" else error,
            )


def execute(engine, e, limits):
    with Session(engine) as db, db.begin():
        j = find_job(db, e.uid, e.id, True)
        authorized(db, (e.uid, j.session_id))
        require(j.status == "queued" and not e.stop.is_set(), "cancelled", 409)
        j.status = "running"
        j.started_at = now()
        j.progress = 5
        args = j.params.copy()
        ceiling = args.pop("reserve")
        name = j.tool
        source = None
        if args.get("source_id"):
            file = find_file(db, e.uid, UUID(args["source_id"]), e.cid)
            storage.check(file)
            source = file.checksum

    def progress(value):
        with Session(engine) as db, db.begin():
            db.execute(
                update(Job).where(Job.id == e.id, Job.status == "running").values(progress=value)
            )

    stage = storage.path("tmp", e.stage)
    seconds = min(limits.seconds, 35) if name == "source.keep" else limits.seconds
    tools.run(
        tools.Work(
            name,
            tools.Context(stage, args, source),
            e.stop,
            seconds,
            limits.memory_mb * 1024**2,
            progress,
        )
    )
    kind = tools.REGISTRY[name].kind
    require(not stage.is_symlink() and 0 < stage.stat().st_size <= ceiling, "invalid_output", 422)
    with stage.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    fid = uuid4()
    linked = False
    try:
        with Session(engine) as db, db.begin():
            own(db, e.uid, e.cid, True)
            job = find_job(db, e.uid, e.id, True)
            authorized(db, (e.uid, job.session_id))
            require(job.status == "running" and not e.stop.is_set(), "cancelled", 409)
            prev = parent(db, e.uid, e.cid, args)
            version = prev.version + 1 if prev else 1
            obj = File(
                id=fid,
                job_id=e.id,
                kind=kind,
                series_id=prev.series_id if prev else fid,
                parent_id=prev.id if prev else None,
                version=version,
                name=args.get("name", f"sample-v{version}.pdf"),
                stored_bytes=stage.stat().st_size,
                checksum=digest,
            )
            db.add(obj)
            terminal(job, "succeeded")
            db.flush()
            storage.publish(stage, kind, fid)
            linked = True
            require(not e.stop.is_set(), "cancelled", 409)
    except BaseException:
        # A lost commit acknowledgement can still mean success. Never unlink a committed file.
        if linked:
            with Session(engine) as db:
                if db.get(File, fid) is None:
                    storage.cleanup([(kind, fid)])
        raise


class Scheduler:
    def __init__(self, engine, limits):
        self.engine = engine
        self.limits = limits
        self.lock = asyncio.Lock()
        self.waiting = {}
        self.running = {}
        self.tasks = set()
        self.closed = False

    def spawn(self, coro):
        t = asyncio.create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    def can_start(self, uid):
        return (
            len(self.running) < self.limits.parallel
            and sum(e.uid == uid for e in self.running.values()) < self.limits.per_user
        )

    async def submit(self, owner, cid, submission, mid, tool, params, stage, live=None):
        async with self.lock:
            require(not self.closed, "unavailable", 503)
            can = self.can_start(owner[0])
            jid, created = await asyncio.to_thread(
                register,
                self.engine,
                owner,
                cid,
                submission,
                mid,
                tool,
                params,
                can or len(self.waiting) < self.limits.waiting,
            )
            if created:
                e = Entry(jid, owner[0], cid, stage, live=live)
                self.waiting[jid] = e
                e.timer = asyncio.get_running_loop().call_later(
                    self.limits.wait_seconds, lambda: self.spawn(self.abort(e, "queue_timeout"))
                )
                self.dispatch()
            return jid, created

    def dispatch(self):
        for jid, e in list(self.waiting.items()):
            if not self.closed and self.can_start(e.uid):
                self.running[jid] = self.waiting.pop(jid)
                e.timer.cancel()
                self.spawn(self.run(e))

    async def run(self, e):
        error = None
        try:
            if e.live is None:
                await asyncio.to_thread(execute, self.engine, e, self.limits)
            else:
                from . import pipeline

                await pipeline.execute(self.engine, e, self.limits)
        except Reject as ex:
            error = ex.code
            logger.warning(
                "office job=%s error=%s rule=%s",
                e.id,
                error,
                ex.layer
                if error in {"invalid_slide_plan", "invalid_slide_content", "slide_page_count"}
                else "-",
            )
        except Exception:  # noqa: BLE001 - seal a failed child without logging file contents
            error = "worker_failure"
            logger.error("office worker failure job=%s", e.id)
        finally:
            try:
                if error:
                    await asyncio.to_thread(
                        settle, self.engine, e.id, "cancelled" if e.stop.is_set() else error
                    )
            finally:
                await asyncio.to_thread(storage.cleanup, [("tmp", e.stage)])
                async with self.lock:
                    self.running.pop(e.id, None)
                    self.dispatch()

    async def abort(self, e, reason):
        async with self.lock:
            if e.id in self.waiting:
                e.timer.cancel()
                self.waiting.pop(e.id)
                await asyncio.to_thread(storage.cleanup, [("tmp", e.stage)])
                await asyncio.to_thread(settle, self.engine, e.id, reason)
            elif reason != "queue_timeout" and e.id in self.running:
                e.stop.set()

    async def cancel(self, uid, jid):
        def validate():
            with Session(self.engine) as db:
                find_job(db, uid, jid)

        await asyncio.to_thread(validate)
        e = self.waiting.get(jid) or self.running.get(jid)
        if e:
            await self.abort(e, "cancelled")

    async def check_sessions(self):
        entries = [*self.waiting.values(), *self.running.values()]

        def revoked():
            invalid = []
            with Session(self.engine) as db:
                for e in entries:
                    j = db.get(Job, e.id)
                    if j is None:
                        invalid.append(e)
                    elif j.status in ("running", "queued"):
                        try:
                            authorized(db, (e.uid, j.session_id))
                        except Reject:
                            invalid.append(e)
            return invalid

        for e in await asyncio.to_thread(revoked):
            await self.abort(e, "cancelled")

    async def forget(self, cid=None):
        if cid is None:
            self.closed = True
        for e in [*self.waiting.values(), *self.running.values()]:
            if not cid or cid == e.cid:
                await self.abort(e, "cancelled")
        if self.closed and self.tasks:
            await asyncio.gather(*list(self.tasks), return_exceptions=True)
