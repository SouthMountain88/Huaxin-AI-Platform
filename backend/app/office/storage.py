"""All object paths are server generated, relative to the chat private root."""

import hashlib
import os
import re
from pathlib import Path
from uuid import UUID

from sqlalchemy import BigInteger, func, select, text

from app.control.shared import now
from app.db.models import Conversation as Chat
from app.db.models import ConversationAttachment
from app.db.models import OfficeFile as File
from app.db.models import OfficeJob as Job
from app.gateway.extract import LIMIT
from app.gateway.protocol import Reject, require


def directory(kind):
    from app.gateway.history import private

    require(kind in {"original", "result", "tmp"}, "storage_unavailable", 503)
    root = private()
    for part in ("office", kind):
        root = root / part
        require(not root.is_symlink() and not root.is_junction(), "storage_unavailable", 503)
        root.mkdir(mode=0o700, exist_ok=True)
    return root


def path(kind, key: UUID):
    target = directory(kind) / key.hex
    if kind == "tmp":
        require(not target.is_symlink() and not target.is_junction(), "storage_unavailable", 503)
        target.mkdir(mode=0o700, exist_ok=True)
        return target / key.hex
    return target


def check(file):
    require(file.expires_at is None or file.expires_at > now(), "expired", 410)
    p = path(file.kind, file.id)
    try:
        require(
            not p.is_symlink() and p.is_file() and p.stat().st_size == file.stored_bytes,
            "file_missing",
            410,
        )
        with p.open("rb") as src:
            require(
                hashlib.file_digest(src, "sha256").hexdigest() == file.checksum, "corrupt_file", 410
            )
        return p
    except OSError:
        require(False, "file_missing", 410)


def cleanup(items):
    ok = True
    for kind, key in items:
        try:
            if kind == "tmp":
                discard_stage(directory(kind) / key.hex)
            else:
                path(kind, key).unlink(missing_ok=True)
        except (OSError, Reject):
            ok = False
    return ok


def discard_stage(folder):
    # Only this task's private scratch directory. No following reparse points.
    import shutil

    if folder.is_symlink() or folder.is_junction():
        raise OSError("indirect office stage")
    if folder.is_dir():
        shutil.rmtree(folder)
    else:
        folder.unlink(missing_ok=True)


def sweep(db):
    """Only after exclusive gateway lease acquisition, before readiness."""
    from app.gateway.history import private

    if not (private() / "office").exists():
        return
    for kind in ("tmp", "original", "result"):
        keep = (
            set()
            if kind == "tmp"
            else {x.hex for x in db.scalars(select(File.id).filter_by(kind=kind))}
        )
        for p in directory(kind).iterdir():
            if re.fullmatch("[0-9a-f]{32}", p.name) and p.name not in keep:
                if kind == "tmp":
                    discard_stage(p)
                elif not p.is_dir():
                    p.unlink(missing_ok=True)


def usage(db, uid):
    # Same transaction-level lock as chat attachment persistence.
    db.execute(text("SELECT pg_advisory_xact_lock(1050319)"))
    sums = []
    for col, q in [
        (
            File.stored_bytes,
            select()
            .select_from(File)
            .join(Job, Job.id == File.job_id)
            .join(Chat, Chat.id == Job.conversation_id),
        ),
        (
            Job.params["reserve"].astext.cast(BigInteger),
            select()
            .select_from(Job)
            .join(Chat, Chat.id == Job.conversation_id)
            .where(Job.status.in_(("queued", "running"))),
        ),
    ]:
        sums.append(
            db.execute(
                q.with_only_columns(func.sum(col), func.sum(col).filter(Chat.user_id == uid))
            ).one()
        )
    return tuple(sum(i or 0 for i in pair) for pair in zip(*sums))


def reserve(db, uid, size):
    total, mine = usage(db, uid)
    a, b = db.execute(
        select(
            func.sum(ConversationAttachment.stored_bytes),
            func.sum(ConversationAttachment.stored_bytes).filter(Chat.user_id == uid),
        ).join(Chat)
    ).one()
    require(
        total + (a or 0) + size <= LIMIT["history_global_bytes"]
        and mine + (b or 0) + size <= LIMIT["history_user_bytes"],
        "history_capacity",
        413,
    )


def publish(stage: Path, kind, key):
    # Same-volume atomic no-clobber publication. Only a committed DB row permits download.
    target = path(kind, key)
    os.link(stage, target)
    return target
