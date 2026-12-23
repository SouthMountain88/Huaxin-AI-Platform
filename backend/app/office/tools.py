"""Fixed tools only. The child reads a bounded manifest on stdin, never a command line from users."""

import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Literal
from uuid import UUID

import psutil
from pydantic import BaseModel, ConfigDict, Field


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pages: int = Field(default=1, strict=True, ge=1, le=2)
    source_id: UUID | None = None
    previous_id: UUID | None = None


class Original(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    checksum: str
    size: int


@dataclass(frozen=True)
class Context:
    stage: Path
    params: dict
    source_hash: str | None


@dataclass(frozen=True)
class Tool:
    description: str
    schema: type[BaseModel]
    kind: Literal["original", "result"]
    execute: Callable
    verify: Callable


def create_pdf(ctx):
    from reportlab.pdfgen.canvas import Canvas

    c = Canvas(str(ctx.stage), pagesize=(595, 842), invariant=True)
    for n in range(ctx.params["pages"]):
        c.setFillColorRGB(0.07, 0.25, 0.46)
        c.setFont("Helvetica-Bold", 24)
        c.drawString(48, 760, "HIMC   /   Office sample")
        c.setFont("Helvetica", 12)
        c.drawString(48, 715, "Synthetic validation document   |   Page " + str(n + 1))
        if ctx.source_hash:
            c.setFont("Courier", 10)
            c.drawString(48, 652, "Input SHA-256")
            c.drawString(48, 632, ctx.source_hash)
        c.showPage()
    c.save()


def verify_pdf(ctx):
    import pypdfium2 as pdf

    doc = pdf.PdfDocument(ctx.stage)
    try:
        if len(doc) != ctx.params["pages"]:
            raise ValueError
        for i in range(len(doc)):
            page = doc[i]
            text = page.get_textpage()
            body = text.get_text_bounded()
            if f"Page {i + 1}" not in body or (ctx.source_hash and ctx.source_hash not in body):
                raise ValueError
            text.close()
            page.close()
    finally:
        doc.close()


def verify_original(ctx):
    import zipfile

    from app.gateway.extract import extension, extract

    p = ctx.params
    if ctx.stage.stat().st_size != p["size"]:
        raise ValueError
    raw = ctx.stage.read_bytes()
    if hashlib.sha256(raw).hexdigest() != p["checksum"]:
        raise ValueError
    # Apply RC5's full parser and archive protections first.
    extract(p["name"], raw)
    if extension(p["name"]) in ("xlsx", "pptx", "docx"):
        with zipfile.ZipFile(ctx.stage) as z:
            check_package(z, extension(p["name"]))


def check_package(z, ext):
    import re
    from urllib.parse import unquote

    from defusedxml.ElementTree import fromstring

    main, media = {
        "docx": ("word/document.xml", "wordprocessingml.document"),
        "pptx": ("ppt/presentation.xml", "presentationml.presentation"),
        "xlsx": ("xl/workbook.xml", "spreadsheetml.sheet"),
    }[ext]
    mime = f"application/vnd.openxmlformats-officedocument.{media}.main+xml"
    content = fromstring(z.read("[Content_Types].xml"), forbid_dtd=True)
    if not any(r.get("PartName") == "/" + main and r.get("ContentType") == mime for r in content):
        raise ValueError
    for name in z.namelist():
        lower = name.lower()
        if lower.endswith(".rels"):
            base = Path(name).parent.parent.as_posix()
            for rel in fromstring(z.read(name), forbid_dtd=True):
                target = unquote(rel.get("Target", "")).split("#", 1)[0]
                if (
                    rel.get("TargetMode", "Internal") != "Internal"
                    or not target
                    or target.startswith("//")
                    or ":" in target
                    or "\\" in target
                ):
                    raise ValueError
                parts = [] if target.startswith("/") or base == "." else base.split("/")
                for part in target.split("/"):
                    if part == "..":
                        if not parts:
                            raise ValueError
                        parts.pop()
                    elif part not in ("", "."):
                        parts.append(part)
                if "/".join(parts) not in z.namelist():
                    raise ValueError
        elif lower.endswith(".xml"):
            root = fromstring(z.read(name), forbid_dtd=True)
            for node in root.iter():
                tag = node.tag.rpartition("}")[2].lower()
                if tag in {"ddeitem", "ddelink", "oleobject", "altchunk", "control"}:
                    raise ValueError
                if tag in {"f", "instrtext", "fldsimple", "formula"}:
                    instruction = " ".join([node.text or "", *node.attrib.values()])
                    if re.search(
                        r"(?i)\b(?:DDE(?:AUTO)?|INCLUDETEXT|INCLUDEPICTURE|WEBSERVICE|HYPERLINK|RTD)\b|\|",
                        instruction,
                    ):
                        raise ValueError


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.office import rendering

REGISTRY = {
    **{
        key: Tool(key, rendering.Phase, "result", rendering.execute, rendering.verify)
        for key in rendering.ACTIONS
    },
    "sample.pdf": Tool(
        "Fixed synthetic PDF, optionally cite a private file digest",
        Parameters,
        "result",
        create_pdf,
        verify_pdf,
    ),
    "source.keep": Tool(
        "Retain an explicitly supplied original",
        Original,
        "original",
        lambda ctx: None,
        verify_original,
    ),
}


@dataclass(frozen=True)
class Work:
    tool: str
    context: Context
    cancel: Event
    seconds: float
    rss: int
    progress: Callable


def run(work: Work):
    """Own the process until reaped, including during cancellation."""
    from app.gateway.protocol import Reject

    ctx = work.context
    env = {
        k: v for k, v in os.environ.items() if k.upper() in {"PATH", "LANG", "SYSTEMROOT", "WINDIR"}
    }
    env.update(
        TMPDIR=str(ctx.stage.parent),
        TEMP=str(ctx.stage.parent),
        TMP=str(ctx.stage.parent),
        OMP_THREAD_LIMIT="1",
    )
    if sys.platform == "linux":
        env["LD_LIBRARY_PATH"] = str(Path(sys.prefix) / "lib")
    end = time.monotonic() + work.seconds
    if work.cancel.is_set():
        raise Reject(409, "cancelled")
    with subprocess.Popen(
        [sys.executable, "-I", "-B", str(Path(__file__).resolve())],
        cwd=ctx.stage.parent,
        env=env,
        start_new_session=sys.platform == "linux",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as proc:
        try:
            if hasattr(psutil.Process, "cpu_affinity"):
                worker = psutil.Process(proc.pid)
                worker.cpu_affinity(worker.cpu_affinity()[:2])
            proc.stdin.write(
                json.dumps([work.tool, ctx.stage.name, ctx.params, ctx.source_hash]).encode()
            )
            proc.stdin.close()
            work.progress(40)
            while proc.poll() is None:
                if work.cancel.wait(0.04):
                    raise Reject(409, "cancelled")
                if time.monotonic() >= end:
                    raise Reject(408, "task_timeout")
                try:
                    root = psutil.Process(proc.pid)
                    if (
                        sum(p.memory_info().rss for p in [root, *root.children(recursive=True)])
                        > work.rss
                    ):
                        raise Reject(413, "memory_limit")
                except psutil.NoSuchProcess:
                    pass
            if time.monotonic() > end:
                raise Reject(408, "task_timeout")
            if proc.returncode:
                raise Reject(
                    422, "invalid_original" if work.tool == "source.keep" else "quality_failed"
                )
            work.progress(85)
        finally:
            if proc.poll() is None:
                if sys.platform == "linux":
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    try:
                        for child in psutil.Process(proc.pid).children(recursive=True):
                            child.kill()
                    except psutil.NoSuchProcess:
                        pass
                    proc.kill()
                proc.wait()


if __name__ == "__main__":
    os.umask(0o077)
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_FSIZE, (512 << 20, 512 << 20))
    key, leaf, params, sha = json.loads(sys.stdin.buffer.read(4096))
    if UUID(hex=leaf).hex != leaf:
        raise ValueError
    tool = REGISTRY[key]
    if key in rendering.ACTIONS and rendering.ACTIONS[key] != params.get("step"):
        raise ValueError
    ctx = Context(
        Path.cwd() / leaf, tool.schema.model_validate(params).model_dump(mode="json"), sha
    )
    tool.execute(ctx)
    tool.verify(ctx)
