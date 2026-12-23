"""Only synthetic material. No model transport other than explicit loopback."""

import asyncio
import base64
import io
import json
import time
import uuid
from pathlib import Path

import httpx
from p1gate import Halt, ensure
from PIL import Image, ImageDraw

from phase5.plan import chat
from phase5.rc2_web import API, MODEL, SITE

GW = "http://127.0.0.1:18580"
EMB = "qwen3-embedding-4b"
RANK = "qwen3-reranker-0.6b"
SHORT = "简述工作交接的三个步骤，每条不超过四十字。"


def picture(i, w):
    img = Image.new("RGB", (w, w // 2), "white")
    d = ImageDraw.Draw(img)
    x = w // 4 if i % 2 == 0 else w * 3 // 4
    r = w // 6
    for k in range(0, w, 32):
        d.line((k, 0, k, w // 2), fill="#e8e8e8")
    d.ellipse(
        (x - r, w // 4 - r, x + r, w // 4 + r),
        fill=["red", "blue", "green", "purple", "orange"][i],
    )
    b = io.BytesIO()
    img.save(b, format="PNG")
    return b.getvalue()


def imagebody(n):
    w = {1: 1024, 3: 1536, 5: 3072}[n]
    parts = [
        {
            "type": "image_url",
            "image_url": {
                "url": "data:image/png;base64," + base64.b64encode(picture(i, w)).decode()
            },
        }
        for i in range(n)
    ]
    return parts + [{"type": "text", "text": "按顺序每张只写圆的颜色和位置左右，不解释。"}]


def prompt(scene):
    if scene in ("medium", "long"):
        return "根据下列模拟记录简述主要工作。" + "复核清单后安排交付。" * (
            185 if scene == "medium" else 1090
        )
    return {
        "thinking": "三组各有八个球，移走五个还剩多少？请简短推理后回答。",
        "long-output": "请写一篇约千字的项目管理实践指南，按阶段分点。",
        "maximum": "请给出三点整理会议记录的建议。",
    }.get(scene, SHORT)


def usage(value):
    total = value.get("total_tokens")
    out = value.get("completion_tokens")
    ip = value.get("prompt_tokens")
    ensure(type(total) == int and total > 0, "unknown tokens")
    if ip != None:
        ensure(ip + (out or 0) == total, "usage mismatch")
    return {
        "tokens": total,
        "ip": ip,
        "op": out,
        "visual": (value.get("prompt_tokens_details") or {}).get("image_tokens"),
    }


async def post(c, path, data):
    r = await c.post(path, json=data)
    ensure(r.status_code == 200, "HTTP " + str(r.status_code) + " " + path.split("/")[-1])
    return r.json()


async def stream(c, path, body, rec):
    start = time.monotonic()
    first = last = visible = None
    answer = ""
    finish = stats = None
    done = 0
    async with asyncio.timeout(15) as timer, c.stream("POST", path, json=body) as r:
        rec.update(http=r.status_code, rid=r.headers.get("x-request-id", rec.get("rid")))
        if r.status_code != 200:
            raise Halt("stream HTTP " + str(r.status_code))
        async for line in r.aiter_lines():
            if not line.startswith("data:"):
                continue
            raw = line[5:].strip()
            if raw == "[DONE]":
                done += 1
                continue
            part = json.loads(raw)
            ensure(not part.get("error"), "sse error")
            if part.get("usage"):
                stats = usage(part["usage"])
            for choice in part.get("choices", []):
                d = choice.get("delta", {})
                msg = d.get("content") or ""
                now = time.monotonic()
                if msg or d.get("reasoning") or d.get("reasoning_content"):
                    first = first or now
                    last = now
                if msg.strip() and not visible:
                    visible = now
                    ensure(now - start <= 15, "TTFT")
                    timer.reschedule(None)
                answer += msg
                finish = choice.get("finish_reason") or finish
        ensure(done == 1 and finish and stats and visible, "incomplete SSE")
        op = stats["op"]
        rec.update(
            stats,
            finish=finish,
            ttft_ms=round(1000 * (visible - start), 3),
            tpot_ms=1000 * (last - first) / (op - 1) if op and op > 1 else None,
        )
        return answer, r.headers.get("x-conversation-id")


class Driver:
    def __init__(self, g, keys, accounts, emit, offline):
        self.g, self.keys, self.accounts, self.emit, self.offline = (
            g,
            keys,
            accounts,
            emit,
            offline,
        )
        self.records = []
        self.direct_ip = None
        self.clients = []

    async def call(self, c, path, data, idx, kind, **extra):
        start = time.monotonic()
        rec = dict(batch=self.g.batch, idx=idx, kind=kind, utc=time.time(), ok=False, **extra)
        rec["cid"] = uuid.uuid4().hex
        c.headers["X-HX-Trial"] = rec["cid"]
        self.records.append(rec)
        try:
            self.g.dispatch()
            async with asyncio.timeout(45):
                if path.startswith("http://127.0.0.1:8010/"):
                    self.g.debit("direct", rec["cid"])
                    rec["rid"] = str(uuid.uuid4())
                    self.g.reserve(self.direct_ip, 128, rec["rid"])
                if kind == "llm":
                    value, cid = await stream(c, path, data, rec)
                    if rec.get("images") and not self.offline:
                        n = rec["images"]
                        import re

                        colors = re.findall("[红蓝绿紫橙]", value.replace("橘", "橙"))
                        pos = re.findall("[左右]", value)
                        rec.update(colors=colors[:n], positions=pos[:n])
                        ensure(
                            "".join(colors) == "红蓝绿紫橙"[:n]
                            and "".join(pos) == "左右左右左"[:n],
                            "image semantics",
                        )
                else:
                    r = await c.post(path, json=data)
                    rec.update(http=r.status_code, rid=r.headers.get("x-request-id"))
                    ensure(r.status_code == 200, "HTTP " + str(r.status_code))
                    obj = r.json()
                    rec.update(usage(obj["usage"]))
                    cid = None
                    if kind == "embedding":
                        value = obj["data"]
                        ensure(
                            len(value) == 2
                            and all(
                                x["index"] == i and len(x["embedding"]) == 2560
                                for i, x in enumerate(value)
                            ),
                            "embedding",
                        )
                    else:
                        value = [x["index"] for x in obj["results"]]
                        ensure(
                            len(set(value)) == len(value) == 5 and all(0 <= i < 20 for i in value),
                            "rerank",
                        )
                        rec.update(candidates=20, scored=obj.get("scored_document_count"))
                if self.g.row["scene"] == "summary":
                    ensure(rec.get("finish") == "stop", "summary incomplete")
                rec["ok"] = True
                return value, cid
        except BaseException as e:
            rec["error"] = type(e).__name__
            self.g.freeze(str(e) if isinstance(e, Halt) else type(e).__name__)
            raise
        finally:
            rec["ms"] = round(1000 * (time.monotonic() - start), 3)
            self.emit(dict(event="request", **rec))

    async def login(self, c, i):
        user, pwd = self.accounts[i]
        obj = await post(c, "/api/v1/auth/login", {"username": user, "password": pwd})
        c.headers["X-CSRF-Token"] = obj["csrf_token"]

    async def web(self, c, scene, idx):
        from scripts.rc2_ocr import samples

        turns = [(prompt(scene), [])]
        if scene == "ocr-doc":
            turns = [
                ("读出通知日期。", [("scan.pdf", samples()["scanned.pdf"])]),
                (
                    "夜间交通补贴标准是多少？",
                    [("E61.pdf", Path("E61.pdf").read_bytes())],
                ),
            ]
        if scene == "history":
            turns = [
                (
                    "简述文件并观察图片。",
                    [
                        ("red.png", picture(0, 1024)),
                        ("E61.pdf", Path("E61.pdf").read_bytes()),
                    ],
                ),
                ("图中圆是什么颜色？", ["red.png"]),
                ("交通补贴标准是多少？", ["E61.pdf"]),
            ]
        if scene == "summary":
            turns = [("请全文总结，分项说明。", [("F61.pdf", Path("F61.pdf").read_bytes())])]
        if scene == "one-image":
            turns = [("写出圆的颜色和位置左右。", [("red.png", picture(0, 1024))])]
        cid = None
        saved = {}
        for turn, (question, files) in enumerate(turns):
            if scene == "history" and turn == 1:
                ensure((await c.post("/api/v1/auth/logout")).status_code == 204, "logout")
                await self.login(c, 0)
            refs = []
            tic = time.monotonic()
            for f in files:
                if isinstance(f, str):
                    refs.append({"id": saved[f]})
                    continue
                name, raw = f
                resp = await c.post(
                    API + "files",
                    headers={
                        "X-File-Name": name,
                        "Content-Type": "application/octet-stream",
                    },
                    content=raw,
                )
                ensure(resp.status_code == 200, "upload " + str(resp.status_code))
                refs.append({"id": resp.json()["id"]})
            parse = 1000 * (time.monotonic() - tic)
            thread = {"submission": str(uuid.uuid4())}
            if cid and scene == "history":
                thread["id"] = cid
            body = {
                "model": MODEL,
                "stream": True,
                "thread": thread,
                "messages": [{"role": "user", "content": question}],
            }
            if scene != "maximum":
                body["max_tokens"] = 768 if scene == "summary" else 256
            if refs:
                body["attachments"] = refs
            tic = time.monotonic()
            context = await post(c, API + "context", body)
            ms = 1000 * (time.monotonic() - tic)
            count = context.get("requests", 1)
            ensure(count == (3 if scene == "summary" else 1), "plan size " + str(count))
            for step in range(count):
                req = (
                    {
                        "model": MODEL,
                        "analysis_id": context["analysis_id"],
                        "step": step,
                        "confirmed": True,
                    }
                    if refs
                    else body
                )
                _answer, new = await self.call(
                    c,
                    API + "chat/completions",
                    req,
                    idx,
                    "llm",
                    step=step,
                    turn=turn,
                    parse_ms=parse if not step else None,
                    plan_ms=ms if not step else None,
                )
            ensure(new and (not thread.get("id") or new == cid), "thread")
            cid = new
            tic = time.monotonic()
            opened = await post(c, API + "conversations", {"action": "open", "id": cid})
            saved = {f["name"]: f["id"] for f in opened["files"] if f["available"]}
            ensure(opened["messages"][-1]["body"] and len(saved) >= len(files), "restore")
            self.emit(
                {
                    "event": "history",
                    "batch": self.g.batch,
                    "idx": idx,
                    "turn": turn,
                    "read_ms": 1000 * (time.monotonic() - tic),
                    "files": len(saved),
                }
            )

    async def lane(self, c, i):
        r = self.g.row
        scene, path = r["scene"], r["path"]
        if scene == "image-text":
            scene = "one-image" if i < 3 else "short"
        if path == "mixed":
            scene = ["short", "medium", "one-image", "short", "pipeline"][i % 5]
        if path == "web" or path == "mixed" and i % 5 < 3:
            return await self.web(c, scene, i)
        if scene in ("embedding", "pipeline"):
            await self.call(
                c,
                "/v1/embeddings",
                {"model": EMB, "input": ["apple", "banana"]},
                i,
                "embedding",
            )
        if scene in ("rerank", "pipeline"):
            docs = [f"Group {j} review" for j in range(20)]
            hits, _ = await self.call(
                c,
                "/v1/rerank",
                {"model": RANK, "query": "review", "documents": docs, "top_n": 5},
                i,
                "rerank",
            )
        if scene in ("embedding", "rerank"):
            return
        n = {"one-image": 1, "three-image": 3, "five-image": 5}.get(scene, 0)
        q = self.images if n else prompt(scene)
        if scene == "pipeline":
            q = "概括下列安排。" + " ".join(docs[k] for k in hits)
        size = {"medium": 256, "long": 256, "thinking": 512, "long-output": 1024}.get(scene, 128)
        body = chat(q, size, scene == "thinking") | {"model": MODEL}
        url = (
            "http://127.0.0.1:8010/v1/chat/completions"
            if path == "direct"
            else "/v1/chat/completions"
        )
        await self.call(c, url, body, i, "llm", images=n)

    async def batch(self):
        r = self.g.row
        self.records = []
        if self.g.batch == 1:
            from app.core.config import get_settings
            from app.gateway.protocol import prompt_count
            from phase5.rc2_web import sdk

            spec = get_settings().catalogue.models[0]
            self.direct_ip, method = await asyncio.to_thread(
                prompt_count, spec, chat(SHORT, 128) | {"model": MODEL}
            )
            ensure(
                0 < self.direct_ip <= 256 and method == "upstream_template",
                "calibration",
            )
            totals = await asyncio.to_thread(sdk, self.keys[0])
            return totals
        n = self.g.tier
        self.images = imagebody(
            {"one-image": 1, "three-image": 3, "five-image": 5}.get(r["scene"], 1)
        )
        from contextlib import AsyncExitStack

        async with AsyncExitStack() as stack:
            clients = []
            for i in range(n):
                path = r["path"]
                base = GW if path == "gateway" else SITE
                web = path == "web" or path == "mixed" and i % 5 < 3
                h = {}
                if web:
                    h = {"Origin": SITE}
                elif path != "direct":
                    j = (
                        30 + i // 5
                        if path == "mixed" and i % 5 == 4
                        else (10 + i // 5 if path == "mixed" else i)
                    )
                    h = {"Authorization": "Bearer " + self.keys[j]}
                c = await stack.enter_async_context(
                    httpx.AsyncClient(base_url=base, trust_env=False, headers=h, timeout=45)
                )
                if web:
                    await self.login(c, i // 5 * 3 + i % 5)
                clients.append(c)

            async def timed(c, i):
                try:
                    async with asyncio.timeout(45 if path != "web" else 175):
                        await self.lane(c, i)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - fail closed on any transport, guard or monitor fault
                    self.g.freeze(str(exc) if isinstance(exc, Halt) else type(exc).__name__)
                    return exc

            tic = time.monotonic()
            for wave in range(3 if r["scene"] == "steady" else 1):
                if wave:
                    await asyncio.sleep(max(0, tic + 60 * wave - time.monotonic()))
                self.g.dispatch()
                await asyncio.gather(*(timed(c, i) for i, c in enumerate(clients)))
                if self.g.cause:
                    raise Halt(self.g.cause)
            self.emit({"event": "work", "batch": self.g.batch, "seconds": time.monotonic() - tic})
            return [x["tokens"] for x in self.records]
