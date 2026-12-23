"""Private, session-scoped text fragments. Only opaque handles cross the browser boundary."""

import asyncio
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from urllib.parse import unquote

import psutil
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.requests import ClientDisconnect

from app.control.keys import grants, policy
from app.control.shared import now
from app.core.config import get_settings
from app.db.models import QuotaPolicy, SystemSettings, User, UserSession

from . import history
from .admission import identity
from .documents import Chunk, plan, render
from .extract import FORMATS, LIMIT, Invalid, extension
from .protocol import Reject, parse, prepare, require, valid_text

router = APIRouter(prefix="/api/v1/playground")
CHAT = "/v1/chat/completions"
MIMES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "pdf": "application/pdf",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "csv": "text/csv",
    "txt": "text/plain",
    "md": "text/markdown",
    "json": "application/json",
}


def reply(data, status=200):
    return JSONResponse(data, status_code=status, headers={"Cache-Control": "no-store"})


def auth(request):
    rt = request.app.state.gateway
    require(rt.ready, "unavailable", 503)
    with Session(rt.engine) as db:
        user, _ = identity(request, db, "playground")
        spec = rt.by_path[CHAT]
        require(spec.model_id in grants(db, user.id), "model_forbidden", 403)
        _, caps = policy(db, QuotaPolicy.user_id == user.id, db.get(SystemSettings, 1))
        return (user.id, request.state.session_id), caps


def worker(name, raw, cancel, native=False):
    # No user data in argv, files, tracebacks or inherited database variables.
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "SYSTEMROOT",
            "WINDIR",
            "PATH",
            "LANG",
            "TEMP",
            "TMP",
            "SYSTEMDRIVE",
            "LOCALAPPDATA",
            "USERPROFILE",
        }
    }
    if sys.platform == "linux" and (Path(sys.prefix) / "bin/tesseract").is_file():
        env["LD_LIBRARY_PATH"] = str(Path(sys.prefix) / "lib")
    with (
        subprocess.Popen(
            [sys.executable, "-I", "-B", str(Path(__file__).with_name("extract.py"))],
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=sys.platform == "linux",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as proc,
        ThreadPoolExecutor(max_workers=1) as pipe,
    ):
        try:
            payload = json.dumps([name, native]).encode() + b"\n" + raw
            child = psutil.Process(proc.pid)
            end = time.monotonic() + LIMIT["timeout_seconds"]
            # A large Linux stdin may still be partially written after 200 ms.
            # Keep one communicate() alive while the supervisor checks cancellation/RSS.
            io = pipe.submit(proc.communicate, input=payload)
            while True:
                if cancel.is_set() or time.monotonic() > end:
                    raise Invalid("解析已取消或超时，请拆分文件")
                try:
                    rss = child.memory_info().rss
                    if sys.platform == "linux":
                        for sub in child.children():
                            try:
                                rss += sub.memory_info().rss
                            except psutil.NoSuchProcess:
                                continue
                    if rss > LIMIT["worker_rss_bytes"]:
                        raise Invalid("解析内存超限，请拆分文件")
                except psutil.NoSuchProcess:
                    pass
                try:
                    out, _ = io.result(timeout=0.2)
                    break
                except TimeoutError:
                    continue
            ensure_worker = proc.returncode == 0 and len(out) <= 5000000
            if not ensure_worker:
                raise Invalid("解析失败，请转换格式或拆分文件")
            result = json.loads(out)
            if "error" in result:
                raise Invalid(result["error"])
            return result
        finally:
            if proc.poll() is None:
                if sys.platform == "linux":
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    proc.kill()
                proc.wait()


class Store:
    def __init__(self):
        self.items = {}
        self.tasks = {}
        self.planners = threading.BoundedSemaphore(LIMIT["analysis_slots"])
        self.lock = threading.RLock()
        self.parsers = asyncio.Semaphore(LIMIT["parallel_parsers"])

    def purge(self, owners=None):
        with self.lock:
            for key, v in list(self.items.items()):
                if v["until"] <= time.monotonic() or (owners is not None and v["owner"] in owners):
                    self.items.pop(key)["cancel"].set()

            for task in list(self.tasks.values()):
                if (
                    (owners and task.owner in owners)
                    or task.until <= time.monotonic()
                    or any(k not in self.items for k in task.keys)
                ):
                    del self.tasks[task.id]

    def analyze(self, owner, data, spec, caps, save=False, thread=None):
        require(self.planners.acquire(blocking=False), "busy", 429)
        try:
            task = plan(self, owner, data, spec, caps, thread)
            if thread:
                thread.omitted += task.omitted // 2
                task.keys = list(thread.pending)
                task.thread = thread
                thread.coverage = {
                    "strategy": task.mode,
                    "coverage": task.coverage,
                    "history_omitted": thread.omitted,
                    "requests": task.calls,
                }
            if save:
                with self.lock:
                    for k in task.keys:
                        self.find(owner, k)
                    for t in list(self.tasks.values()):
                        if t.owner == owner and not t.active and t.cursor == 0:
                            del self.tasks[t.id]
                    require(len(self.tasks) < LIMIT["active_files"], "busy", 429)
                    self.tasks[task.id] = task
            return task
        finally:
            self.planners.release()

    def claim(self, owner, data):
        with self.lock:
            self.purge()
            key = data.get("analysis_id")
            require(
                isinstance(key, str) and set(data) <= {"model", "analysis_id", "step", "confirmed"}
            )
            task = self.tasks.get(key)
            require(task and task.owner == owner, "analysis_expired", 404)
            require(
                task.data["model"] == data["model"]
                and type(data.get("step")) is int
                and task.cursor == data["step"]
                and not task.active,
                "analysis_conflict",
                409,
            )
            require(task.calls == 1 or data.get("confirmed") is True, "summary_confirmation", 409)
            task.active = True
            if task.cursor == task.calls - 1:
                del self.tasks[key]
            return task

    def advance(self, task, values, text, stop):
        with self.lock:
            self.purge()
            if task.id not in self.tasks:
                return False
            if task.advance(values, text, stop):
                return True
            self.tasks.pop(task.id, None)
            return False

    def sweep(self, engine):
        self.purge()
        with self.lock:
            owners = {v["owner"] for v in self.items.values()} | {
                t.owner for t in self.tasks.values()
            }
        if not owners:
            return
        with Session(engine) as db:
            t = now()
            active = db.execute(
                select(UserSession.user_id, UserSession.id)
                .join(User)
                .where(
                    UserSession.id.in_([o[1] for o in owners]),
                    UserSession.revoked_at.is_(None),
                    UserSession.expires_at > t,
                    (
                        (UserSession.expires_at - UserSession.created_at > timedelta(days=1))
                        | (
                            UserSession.last_seen_at
                            > t - timedelta(minutes=get_settings().idle_minutes)
                        )
                    ),
                    User.disabled_at.is_(None),
                    User.deleted_at.is_(None),
                )
            ).all()
        self.purge(owners - set(active))

    def add(self, owner, name, size):
        with self.lock:
            self.purge()
            require(
                sum(x["size"] for x in self.items.values() if "blocks" not in x) + size
                <= LIMIT["staged_upload_bytes"],
                "busy",
                429,
            )
            mine = [v for v in self.items.values() if v["owner"] == owner]
            require(len(self.items) < LIMIT["active_files"], "busy", 429)
            require(
                len(mine) < LIMIT["count"]
                and sum(x["size"] for x in mine) + size <= LIMIT["total_bytes"],
                "attachment_limit",
                413,
            )
            key = secrets.token_urlsafe(24)
            self.items[key] = {
                "owner": owner,
                "size": size,
                "name": name,
                "cancel": threading.Event(),
                "until": time.monotonic() + LIMIT["ttl_seconds"],
            }
            return key, self.items[key]

    def find(self, owner, key):
        with self.lock:
            self.purge()
            v = self.items.get(key) if isinstance(key, str) else None
            require(v and v["owner"] == owner, "attachment_expired", 404)
            return v

    def remove(self, owner, key):
        with self.lock:
            self.find(owner, key)
            self.items.pop(key)["cancel"].set()
            self.purge()

    def sources(self, owner, payload, thread=None):
        if "attachments" not in payload:
            return payload
        data = dict(payload)
        refs = data.pop("attachments")
        messages = data.get("messages")
        require(isinstance(refs, list) and 0 < len(refs) <= LIMIT["count"])
        require(
            isinstance(messages, list)
            and messages
            and all(
                isinstance(m, dict) and m.get("role") in ("assistant", "user") for m in messages
            )
            and all(set(m) == {"role", "content"} and valid_text(m["content"]) for m in messages)
            and messages[-1].get("role") == "user"
            and isinstance(messages[-1].get("content"), str)
            and messages[-1]["content"].strip()
        )
        seen = set()

        for ref in refs:
            require(type(ref) is dict and set(ref) <= {"id", "parts"})
            key = ref.get("id")
            require(isinstance(key, str) and key not in seen)
            seen.add(key)
            item = thread.saved[key] if thread and key in thread.saved else self.find(owner, key)
            require("blocks" in item, "processing", 409)
            blocks = item["blocks"]
            parts = ref.get("parts", list(range(len(blocks))))
            require(
                isinstance(parts, list)
                and 0 < len(parts) <= len(blocks)
                and all(type(n) is int and 0 <= n < len(blocks) for n in parts)
                and len(set(parts)) == len(parts)
            )
            yield key, item, sorted(parts)

    def expand(self, owner, payload):
        """Unbudgeted rendering for protocol tests. Admission always uses analyze()."""
        if "attachments" not in payload:
            return payload
        items, pieces = [], []
        for _, item, ids in self.sources(owner, payload):
            pieces.extend(Chunk(len(items), i, *item["blocks"][i], "") for i in ids)
            items.append(item)
        return render(payload, items, pieces, "full")


@router.post("/files")
@router.delete("/files/{key}")
@router.post("/files/{key}/match")
@router.post("/context")
@router.post("/conversations")
@router.post("/file-limits")
async def files(request: Request):
    rt = request.app.state.gateway
    store = rt.files
    entry = None
    keep = False
    job = None
    try:
        owner, caps = await asyncio.to_thread(auth, request)
        native = getattr(rt.by_path[CHAT], "native_vision", False)
        path = request.url.path
        key = request.path_params.get("key")
        if request.method == "DELETE":
            store.remove(owner, key)
            return reply({"removed": True})
        if path.endswith("/file-limits"):
            return reply(
                {
                    **LIMIT,
                    "extensions": sorted(FORMATS),
                    "vision": native,
                    "image_count": getattr(rt.by_path[CHAT], "image_count", LIMIT["image_count"]),
                }
            )
        require(
            not request.query_params
            and request.headers.get("content-encoding", "identity") == "identity"
        )
        size = request.headers.get("content-length", "")
        require(size.isascii() and size.isdigit() and len(size) < 10, "length_required", 411)
        size = int(size)
        if path.endswith("/files"):
            require(0 < size <= LIMIT["file_bytes"], "file_size", 413)
            name = unquote(request.headers.get("x-file-name", ""), errors="strict")
            ext = extension(name)
            mime = request.headers.get("content-type", "").split(";")[0].lower()
            allowed = {MIMES[ext], "application/octet-stream"}
            if ext in ("md", "csv", "json"):
                allowed.add("text/plain")
            if ext == "csv":
                allowed.add("application/vnd.ms-excel")
            require(mime in allowed, "media_mismatch", 415)
            key, entry = store.add(owner, name, size)
        else:
            require(size <= rt.by_path[CHAT].max_body_bytes, "payload_too_large", 413)
        raw = bytearray()
        async with asyncio.timeout(45):
            async for chunk in request.stream():
                require(len(raw) + len(chunk) <= size, "file_size", 413)
                raw.extend(chunk)
        require(len(raw) == size)
        if entry is None:
            data = parse(raw)
            require(isinstance(data, dict))
            if path.endswith("/conversations"):
                result = await asyncio.to_thread(history.manage, rt, owner, data)
                if data.get("action") == "delete" and hasattr(rt, "office"):
                    await rt.office.forget(history.identifier(data["id"]))
                return reply(result)
            if key:
                item = store.find(owner, key)
                terms = data.get("keywords")
                require(isinstance(terms, str) and 0 < len(terms.strip()) <= 150)
                keys = re.split(r"[\s，,]+", terms.lower().strip())
                hits = [
                    i
                    for i, (label, val) in enumerate(item["blocks"])
                    if any(s and s in (label + " " + val).lower() for s in keys)
                ]
                return reply({"parts": hits})
            spec = rt.by_path[CHAT]
            require(data.get("model") == spec.model_id)
            thread = (
                await asyncio.to_thread(history.resolve, rt.engine, owner, data, store)
                if "thread" in data
                else None
            )
            if "attachments" in data:
                task = await asyncio.to_thread(store.analyze, owner, data, spec, caps, True, thread)
                if rt.config.profile == "phase5_real":
                    limit = get_settings().limit
                    require(not limit.paused and time.monotonic() < limit.ends, "trial_closed", 403)
                    require(
                        task.calls <= min(limit.left["llm"], limit.submissions), "trial_limit", 429
                    )
                return reply(task.describe() | (thread.coverage if thread else {}))
            if thread:
                return reply(await asyncio.to_thread(history.fit, data, thread, spec, caps))
            context = data
            snapshot = {}
            await asyncio.to_thread(prepare, spec, context, caps, "playground", False, snapshot)
            return reply(snapshot)
        async with asyncio.timeout(LIMIT["timeout_seconds"] + 5):
            async with store.parsers:
                job = asyncio.create_task(
                    asyncio.to_thread(worker, name, raw, entry["cancel"], native)
                )
                while not job.done():
                    if await request.is_disconnected():
                        raise ClientDisconnect()
                    await asyncio.wait([job], timeout=0.1)
                result = job.result()
        require((await asyncio.to_thread(auth, request))[0] == owner, "session_expired", 401)
        store.find(owner, key)
        entry.update(result)
        keep = True
        return reply(
            {
                "id": key,
                "parts": [s[0] for s in result["blocks"]],
                "notes": result["notes"],
                "ttl_seconds": LIMIT["ttl_seconds"],
            }
        )
    except Reject as exc:
        return reply({"code": exc.code, "message": exc.code}, exc.status)
    except Invalid as exc:
        return reply({"message": str(exc)}, 422)
    except (ClientDisconnect, TimeoutError):
        return reply({"message": "上传或解析已停止，请重试或拆分文件"}, 408)
    except (ValueError, UnicodeError, RecursionError):
        return reply({"message": "文件或请求格式错误"}, 400)
    except Exception:  # noqa: BLE001 - avoid logging attachment details
        return reply({"message": "附件服务暂不可用"}, 503)
    finally:
        if entry is not None and not keep:
            entry["cancel"].set()
            with store.lock:
                store.items.pop(key, None)
            if job:
                await asyncio.gather(job, return_exceptions=True)
