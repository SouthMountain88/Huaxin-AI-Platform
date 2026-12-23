"""Serial RC2 compatibility transactions, called only inside an active batch."""

import json
import time
from uuid import uuid4

import httpx

SITE = "http://127.0.0.1:18581"
API = "/api/v1/playground/"
MODEL = "qwen3.8-27b"


def ok(r):
    if r.status_code != 200:
        raise RuntimeError(
            (
                r.request.url.path,
                r.status_code,
                r.json().get("code") or r.json().get("error", {}).get("code"),
            )
        )
    return r


def login(c, account):
    name, pw = account
    obj = ok(c.post("/api/v1/auth/login", json={"username": name, "password": pw})).json()
    c.headers["X-CSRF-Token"] = obj["csrf_token"]


def upload(c, name, raw):
    return ok(
        c.post(
            API + "files",
            headers={"X-File-Name": name, "Content-Type": "application/octet-stream"},
            content=raw,
        )
    ).json()


def stream(c, body):
    start = time.monotonic()
    with c.stream("POST", API + "chat/completions", json=body) as r:
        if r.status_code != 200:
            r.read()
            ok(r)
        done = 0
        usage = first = finish = None
        for line in r.iter_lines():
            elapsed = time.monotonic() - start
            if elapsed > 45 or (first is None and elapsed > 15):
                raise RuntimeError("response deadline")
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                done += 1
                continue
            part = json.loads(data)
            usage = part.get("usage") or usage
            for ch in part.get("choices", []):
                if (ch.get("delta", {}).get("content") or "").strip() and first is None:
                    first = elapsed
                finish = ch.get("finish_reason") or finish
        if not (first and usage and finish and done == 1):
            raise RuntimeError("incomplete SSE")
        return {
            "request_id": r.headers["x-request-id"],
            "tokens": usage["total_tokens"],
            "ttft_ms": round(first * 1000),
            "done": done,
            "finish": finish,
        }, r.headers


def history(account, raw):
    events = []
    with httpx.Client(base_url=SITE, trust_env=False, headers={"Origin": SITE}, timeout=15) as c:
        login(c, account)
        since = time.monotonic()
        f = upload(c, "E61.pdf", raw)
        parse_ms = round(1000 * (time.monotonic() - since))
        if len(f["parts"]) != 61:
            raise RuntimeError("wrong extraction count")
        fid = f["id"]
        cid = None
        for i, q in enumerate(
            ("这是什么文档？", "夜间交通补贴标准是多少？", "这项补贴凭什么登记？")
        ):
            t = {"submission": str(uuid4())}
            if cid:
                t["id"] = cid
            body = {
                "model": MODEL,
                "stream": True,
                "thread": t,
                "messages": [{"role": "user", "content": q}],
                "attachments": [{"id": fid}],
                "max_tokens": 256,
            }
            start = time.monotonic()
            ctx = ok(c.post(API + "context", json=body)).json()
            plan_ms = round(1000 * (time.monotonic() - start))
            if ctx["requests"] != 1:
                raise RuntimeError("unplanned child request")
            event, h = stream(
                c, {"model": MODEL, "analysis_id": ctx["analysis_id"], "step": 0, "confirmed": True}
            )
            events.append(event)
            if i == 0:
                cid = h["x-conversation-id"]
                if c.post("/api/v1/auth/logout").status_code != 204:
                    raise RuntimeError("logout")
                login(c, account)
            if cid != h["x-conversation-id"]:
                raise RuntimeError("wrong thread")
            tick = time.monotonic()
            data = ok(c.post(API + "conversations", json={"action": "open", "id": cid})).json()
            if (
                len(data["messages"]) != 2 * (i + 1)
                or len(data["files"]) != 1
                or not data["files"][0]["available"]
            ):
                raise RuntimeError("missing history")
            event.update(
                read_ms=round(1000 * (time.monotonic() - tick)),
                plan_ms=plan_ms,
                parse_ms=parse_ms if i == 0 else None,
                template=ctx["prompt_tokens"],
                method=ctx["method"],
            )
            answer = data["messages"][-1]["body"]
            event["matched"] = (
                "手册" in answer if i == 0 else ("87" in answer if i == 1 else "车票" in answer)
            )
            fid = data["files"][0]["id"]
    return events


def sdk(key):
    from typing import Any

    from openai import OpenAI

    base = "http://127.0.0.1:18580/v1"
    with httpx.Client(trust_env=False, follow_redirects=False, timeout=15) as client:
        api = OpenAI(api_key=key, base_url=base, max_retries=0, http_client=client, timeout=15)
        payload = {
            "model": MODEL,
            "messages": [{"role": "user", "content": "Reply only with OK."}],
            "max_tokens": 64,
        }
        normal = api.chat.completions.create(**payload)
        last = None
        text = False
        with api.chat.completions.create(
            **payload, stream=True, stream_options={"include_usage": True}
        ) as reply:
            for r in reply:
                if r.choices and r.choices[0].delta.content:
                    text = True
                if r.usage:
                    last = r.usage
        if not text or not last:
            raise RuntimeError("invalid SDK stream")
        emb = api.post(
            "/embeddings",
            body={"model": "qwen3-embedding-4b", "input": ["apple", "banana"]},
            cast_to=dict[str, Any],
        )
        rr = ok(
            client.post(
                base + "/rerank",
                headers={"Authorization": "Bearer " + key},
                json={
                    "model": "qwen3-reranker-0.6b",
                    "query": "apple fruit",
                    "documents": ["engine", "apple fruit"],
                    "top_n": 1,
                },
            )
        ).json()
        if (
            [v["index"] for v in emb["data"]] != [0, 1]
            or any(len(v["embedding"]) != 2560 for v in emb["data"])
            or rr["results"][0]["index"] != 1
        ):
            raise RuntimeError("wrong model response")
        return [
            normal.usage.total_tokens,
            last.total_tokens,
            emb["usage"]["total_tokens"],
            rr["usage"]["total_tokens"],
        ]
