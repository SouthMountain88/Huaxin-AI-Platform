"""Authenticated session-only office endpoints; never trust actor or filesystem paths in payloads."""

import asyncio
import hashlib
from pathlib import Path
from typing import Literal
from urllib.parse import quote, unquote
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.requests import ClientDisconnect

from app.db.models import OfficeFile as File
from app.db.models import OfficeJob as Job
from app.gateway.attachments import MIMES, auth, reply
from app.gateway.extract import LIMIT, Invalid, extension
from app.gateway.history import own
from app.gateway.protocol import Reject, parse, require

from . import routing, storage, tools
from .service import Limits, Scheduler, find_file, find_job, recover

router = APIRouter(prefix="/api/v1/playground/office")


def authenticate(request):
    # Chrome omits Origin for same-origin GET requests, including download links.
    if request.method != "GET":
        return auth(request)[0]
    from app.control.auth import require_active, require_session
    from app.control.shared import Problem
    from app.core.config import get_settings

    origin = request.headers.get("origin")
    require(
        origin == get_settings().frontend_origin
        if origin is not None
        else request.headers.get("sec-fetch-site") == "same-origin",
        "origin_invalid",
        403,
    )
    with Session(request.app.state.gateway.engine) as db:
        try:
            identity = require_session(request, db)
            user = require_active(identity)
        except Problem as exc:
            raise Reject(exc.status, exc.code) from None
        return user.id, identity.session.id


async def initialize(rt):
    config = Path(__file__).resolve().parents[2] / "configs/office.json"
    limits = Limits.model_validate_json(config.read_bytes())
    await asyncio.to_thread(recover, rt.engine)
    rt.office = Scheduler(rt.engine, limits)
    rt.office_uploads = asyncio.Semaphore(2)


class Spec(BaseModel, extra="forbid"):
    conversation_id: UUID
    submission_id: UUID
    message_id: UUID | None = None
    tool: Literal["sample.pdf"]
    params: tools.Parameters


def describe(db, job, detail=False):
    files = []
    for obj in db.scalars(select(File).filter_by(job_id=job.id).order_by(File.slot)):
        if detail:
            storage.check(obj)
        files.append(
            {
                "id": str(obj.id),
                "kind": obj.kind,
                "slot": obj.slot,
                "download": f"/api/v1/playground/office/files/{obj.id}/download",
                "name": obj.name,
                "bytes": obj.stored_bytes,
                "sha256": obj.checksum,
                "series_id": str(obj.series_id),
                "version": obj.version,
                "parent_id": str(obj.parent_id) if obj.parent_id else None,
            }
        )
    return {
        "id": str(job.id),
        "tool": job.tool,
        "instruction": job.params.get("instruction"),
        **(
            {"plan": {k: job.params[k] for k in ("intent", "steps", "inputs", "formats")}}
            if job.tool == "office.compose"
            else {}
        ),
        "conversation_id": str(job.conversation_id),
        "submission_id": str(job.submission_id),
        "message_id": str(job.message_id) if job.message_id else None,
        **{
            k: v.isoformat() if v else None
            for k, v in [
                ("created_at", job.created_at),
                ("started_at", job.started_at),
                ("finished_at", job.finished_at),
                ("cancelled_at", job.cancelled_at),
            ]
        },
        "status": job.status,
        "progress": job.progress,
        "timeline": job.params.get("timeline", []),
        "error": job.error,
        "request_ids": [str(x) for x in job.request_ids],
        "receipts": job.params.get("receipts", []),
        "files": files,
    }


def visible(engine, uid, jid):
    with Session(engine) as db:
        return describe(db, find_job(db, uid, jid), True)


def list_jobs(engine, uid, cid, offset=0):
    with Session(engine) as db:
        own(db, uid, cid)
        return {
            "items": [
                describe(db, j)
                for j in db.scalars(
                    select(Job)
                    .filter_by(conversation_id=cid)
                    .order_by(Job.created_at.desc(), Job.id.desc())
                    .offset(offset)
                    .limit(100)
                )
            ]
        }


def remove_delivery(engine, uid, jid):
    # The version FK cascades. Never let deletion of one card silently erase later versions.
    with Session(engine) as db, db.begin():
        cid = find_job(db, uid, jid).conversation_id
        own(db, uid, cid, True)
        j = find_job(db, uid, jid, True)
        require(
            not db.scalar(
                select(Job.id)
                .where(Job.conversation_id == cid, Job.status.in_(["running", "queued"]))
                .limit(1)
            ),
            "office_busy",
            409,
        )
        objects = list(db.execute(select(File.kind, File.id).filter_by(job_id=jid)))
        require(
            not db.scalar(
                select(File.id).where(File.parent_id.in_([key for _, key in objects])).limit(1)
            ),
            "newer_version",
            409,
        )
        db.delete(j)
    return {"removed": True, "cleanup_pending": not storage.cleanup(objects)}


def download(engine, uid, fid):
    with Session(engine) as db:
        f = find_file(db, uid, fid)
        p = storage.check(f)
        mime = MIMES[extension(f.name)]
        return FileResponse(
            p,
            media_type=mime,
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": "attachment; filename*=UTF-8''" + quote(f.name, safe=""),
            },
        )


def length(request, maximum):
    s = request.headers.get("content-length", "")
    require(s.isascii() and s.isdigit() and len(s) < 10, "length_required", 411)
    require(0 < int(s) <= maximum, "file_size", 413)
    require(request.headers.get("content-encoding", "identity") == "identity")
    return int(s)


async def original(rt, request, uid, key):
    size = length(request, LIMIT["file_bytes"])
    name = unquote(request.headers.get("x-file-name", ""), errors="strict")
    ext = extension(name)
    require(ext in ("docx", "xlsx", "pptx", "pdf", "csv"), "unsupported_original", 415)
    require(
        request.headers.get("content-type", "").split(";")[0]
        in (MIMES[ext], "application/octet-stream"),
        "media_mismatch",
        415,
    )
    cid = UUID(request.query_params["conversation_id"])
    sid = UUID(request.query_params["submission_id"])

    def check():
        with Session(rt.engine) as db:
            own(db, uid, cid)

    await asyncio.to_thread(check)
    require(not rt.office_uploads.locked(), "busy", 429)
    async with rt.office_uploads, asyncio.timeout(45):
        dest = storage.path("tmp", key)
        total = 0
        digest = hashlib.sha256()
        with dest.open("xb") as f:

            def write(chunk):
                digest.update(chunk)
                f.write(chunk)

            async for chunk in request.stream():
                total += len(chunk)
                require(total <= size, "file_size", 413)
                await asyncio.to_thread(write, chunk)
        require(total == size, "file_size", 413)
    return (
        cid,
        sid,
        None,
        "source.keep",
        {"name": name, "size": size, "checksum": digest.hexdigest(), "reserve": size},
    )


@router.post("/requests")
@router.post("/jobs")
@router.post("/originals")
@router.get("/jobs")
@router.get("/jobs/{job_id}")
@router.delete("/jobs/{job_id}")
@router.post("/jobs/{job_id}/cancel")
@router.get("/files/{file_id}/download")
async def office(request: Request):
    rt = request.app.state.gateway
    key = uuid4()
    live = None
    retained = False
    try:
        require(rt.ready and await asyncio.to_thread(rt.lease.check), "admission_unavailable", 503)
        owner = await asyncio.to_thread(authenticate, request)
        uid = owner[0]
        if "file_id" in request.path_params:
            return await asyncio.to_thread(
                download, rt.engine, uid, UUID(request.path_params["file_id"])
            )
        if "job_id" in request.path_params:
            jid = UUID(request.path_params["job_id"])
            if request.method == "DELETE":
                return reply(await asyncio.to_thread(remove_delivery, rt.engine, uid, jid))
            if request.method == "POST":
                await rt.office.cancel(uid, jid)
            return reply(await asyncio.to_thread(visible, rt.engine, uid, jid))
        if request.method == "GET":
            return reply(
                await asyncio.to_thread(
                    list_jobs,
                    rt.engine,
                    uid,
                    UUID(request.query_params["conversation_id"]),
                    max(0, int(request.query_params.get("offset", "0"))),
                )
            )
        if request.url.path.endswith("/originals"):
            parts = await original(rt, request, uid, key)
        else:
            natural = request.url.path.endswith("/requests")
            size = length(request, 12288 if natural else 4096)
            raw = bytearray()
            async with asyncio.timeout(10):
                async for chunk in request.stream():
                    require(len(raw) + len(chunk) <= size)
                    raw.extend(chunk)
            require(len(raw) == size)
            if natural:
                spec = routing.Intent.model_validate(parse(raw))
                headers = [
                    (k, v)
                    for k, v in request.scope["headers"]
                    if k in (b"cookie", b"origin", b"x-csrf-token")
                ]
                resolved = await asyncio.to_thread(
                    routing.binding, rt, owner, spec, request.app, headers
                )
                if isinstance(resolved, dict):
                    return reply(resolved)
                if isinstance(resolved, UUID):
                    return reply(await asyncio.to_thread(visible, rt.engine, uid, resolved))
                params, live = resolved
                if spec.workspace:
                    params["instruction"] = spec.text
                parts = (
                    spec.conversation_id,
                    spec.submission_id,
                    UUID(params["answer_id"]) if "answer_id" in params else spec.message_id,
                    "office.compose",
                    params,
                )
            else:
                spec = Spec.model_validate(parse(raw))
                parts = (
                    spec.conversation_id,
                    spec.submission_id,
                    spec.message_id,
                    spec.tool,
                    spec.params.model_dump(mode="json") | {"reserve": 65536},
                )
        submission = asyncio.create_task(rt.office.submit(owner, *parts, key, live))
        try:
            jid, retained = await asyncio.shield(submission)
        except asyncio.CancelledError:
            # Resolve ownership of a staged original even if the HTTP client departed during COMMIT.
            jid, retained = await submission
            raise
        return reply(
            await asyncio.to_thread(visible, rt.engine, uid, jid), 202 if retained else 200
        )
    except Reject as e:
        return reply({"code": e.code}, e.status)
    except (KeyError, ValueError, Invalid, ValidationError, RecursionError):
        return reply({"code": "invalid_office_request"}, 422)
    except (TimeoutError, ClientDisconnect):
        return reply({"code": "upload_interrupted"}, 408)
    except OSError:
        return reply({"code": "storage_unavailable"}, 503)
    finally:
        if not retained and request.url.path.endswith("/originals"):
            await asyncio.to_thread(storage.cleanup, [("tmp", key)])
