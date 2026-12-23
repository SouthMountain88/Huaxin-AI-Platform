"""No production dependencies. Only the fixed loopback mock, deterministic synthetic answers."""

import asyncio
import json

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from app.core.model_config import load_model_config

from .meter import tokens

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
registry = {s.upstream_path: s for s in load_model_config().models}


# Test controls live in process. No HTTP control endpoints or user-selected destinations.
class Controls:
    office_reply = None
    mode = "normal"
    delay = 0.04
    calls = 0
    open = 0
    closed = 0
    active = 0
    peak = 0
    gate = None


controls = Controls()


def event(data):
    return b"data: " + json.dumps(data, ensure_ascii=False).encode() + b"\r\n\r\n"


async def workspace_stream(body, prompt):
    """A bounded fixture for the local chat screen only. No user content is echoed."""
    thinking = body["chat_template_kwargs"]["enable_thinking"]
    reason = "先明确会议目标，再按负责人和时间整理行动项。" if thinking else ""
    content = (
        "### 会议纪要示例\n\n**目标**　确认本周的研发进度与交付安排。\n\n"
        "| 行动项 | 负责人 | 期限 |\n| --- | --- | --- |\n| 核对测试结果 | 研发组 | 周三 |\n| 更新交付清单 | 项目组 | 周五 |\n\n"
        "- 完成率示例 $3/4 = 75\\%$\n- 计算方法\n\n```python\nprint(f'{3/4:.0%}')\n```\n"
    )
    limit = body["max_tokens"]
    if limit < tokens(reason) + 3:
        reason = ""
    answer = content
    while answer and tokens(answer) + tokens(reason) > limit:
        answer = answer[:-1]
    answer = answer or "a"
    count = tokens(answer) + tokens(reason)

    def delta(value, end=None):
        return event(
            {
                "model": body["model"],
                "choices": [{"index": 0, "delta": value, "finish_reason": end}],
            }
        )

    controls.open += 1
    try:
        yield delta({"role": "assistant"})
        for field, text in (("reasoning", reason), ("content", answer)):
            for start in range(0, len(text), 6):
                yield delta({field: text[start : start + 6]})
                await asyncio.sleep(0.085)
        yield delta({}, "stop" if answer == content else "length")
        if body.get("stream_options", {}).get("include_usage"):
            yield event(
                {
                    "choices": [],
                    "usage": {
                        "prompt_tokens": prompt,
                        "completion_tokens": count,
                        "total_tokens": prompt + count,
                    },
                }
            )
        yield b"data: [DONE]\n\n"
    finally:
        controls.open -= 1
        controls.closed += 1


async def stream(body, usage, mode):
    controls.open += 1
    try:

        def chunk(value, finish=None):
            return event(
                {
                    "model": body["model"],
                    "choices": [{"index": 0, "delta": value, "finish_reason": finish}],
                }
            )

        yield b": mock\n\n" + chunk({"role": "assistant"})
        short = body["max_tokens"] < 4 + int(body["chat_template_kwargs"]["enable_thinking"])
        text = chunk({"content": "a" if short else "华a"})
        cut = 1 if short else text.index("华".encode()) + 1
        yield text[:cut]
        await asyncio.sleep(0)
        yield text[cut:]
        if mode == "break":
            return
        await asyncio.sleep(controls.delay)
        if mode == "error_stream":
            yield event({"error": {"message": "hidden"}})
            return
        if mode == "big_stream":
            yield b"x" * 150000
            return
        if not short and body["chat_template_kwargs"]["enable_thinking"]:
            yield chunk({"reasoning_content": "th"})
        yield chunk({"content": "" if short else "b"}) + chunk({}, "stop")
        if body.get("stream_options", {}).get("include_usage") and usage:
            final = event({"choices": [], "usage": usage})
            if mode == "repeat":
                yield final
            yield final
        yield b"data: [DONE]\n\n"
    finally:
        controls.open -= 1
        controls.closed += 1


@app.get("/offline/health")
def health():
    return {"profile": "huaxin-local-mock-v2"}


@app.post("/offline/{path}")
async def infer(path: str, request: Request):
    if any(k in request.headers for k in ("authorization", "cookie", "x-csrf-token")):
        return Response(status_code=400)
    spec = registry.get(request.url.path)
    body = await request.json()
    if spec is None or body["model"] != spec.model_id:
        return Response(status_code=404)
    controls.calls += 1
    controls.active += 1
    controls.peak = max(controls.peak, controls.active)
    mode = controls.mode
    try:
        # A cancelled client may leave before the mock upstream finishes draining.
        gate = controls.gate
        if gate:
            while not gate.is_set():
                await asyncio.sleep(0.005)
        if mode == "delay":
            await asyncio.sleep(controls.delay)
        if mode == "5xx":
            return JSONResponse({"error": "hidden"}, status_code=500)
        if mode == "redirect":
            return Response(status_code=302, headers={"location": "http://invalid.invalid"})
        if mode == "huge":
            return Response(b"x" * (spec.max_response_bytes + 1), media_type="application/json")
        if path == "chat":
            n = 1 + sum(tokens(m["content"]) + 2 for m in body["messages"])
            think = body["chat_template_kwargs"]["enable_thinking"]
            answer = "华ab" if body["max_tokens"] >= 4 + int(think) else "a"
            if not body["stream"] and str(body["messages"][0]["content"]).startswith(
                "HX_OFFICE_JSON_V1\n"
            ):
                req = json.loads(body["messages"][1]["content"])
                contract = {"metrics": ["mean", "max"]} if req["response_kind"] == "metrics" else {}
                title, paragraphs = {
                    "generate": ("新员工安全培训", ["确认设备已经断电。", "操作前检查防护用品。"]),
                    "edit": (
                        "新员工安全培训修订版",
                        ["确认设备已经断电。", "操作前检查防护用品。", "培训后完成签到。"],
                    ),
                    "compute": ("金额分布观察", ["记录金额存在差异，建议复核较高金额的记录。"]),
                    "rebuild": ("培训手册", ["学习设备操作要求。", "按清单复核后签到。"]),
                }[req["task"]]
                if req["task"] == "rebuild" and "升级方案" in req.get("instruction", ""):
                    title = "平台升级方案"
                    paragraphs = ["升级前备份文件。", "验证新版本并确认回退方案。"]
                answer = (
                    controls.office_reply
                    if controls.office_reply is not None
                    else json.dumps(
                        {
                            **({} if req.get("response_kind") == "content" else contract),
                            "title": title,
                            "paragraphs": paragraphs,
                        },
                        ensure_ascii=False,
                    )
                )
                if controls.office_reply is None and req["response_kind"] == "slides":
                    answer = json.dumps(
                        {
                            "title": "新员工安全培训",
                            "style": "培训",
                            "audience": "新员工",
                            "pages": [
                                {
                                    "title": "上岗准备",
                                    "kind": "agenda",
                                    "points": ["检查设备", "确认防护用品"],
                                    "sources": list(range(1, len(req["materials"]) + 1)),
                                },
                                {
                                    "title": "安全操作",
                                    "kind": "chart" if req["task"] == "compute" else "process",
                                    "sources": [1] if req["task"] == "compute" else [],
                                    "points": ["检查电源"]
                                    if req["task"] == "compute"
                                    else ["隔离电源", "复核状态", "登记结果"],
                                },
                                {
                                    "title": "培训回顾",
                                    "kind": "summary",
                                    "points": ["核对清单并签到"],
                                },
                            ],
                        },
                        ensure_ascii=False,
                    )
                if controls.office_reply is None and req["response_kind"] == "summary":
                    answer = json.dumps({"summary": req["material"][:180]}, ensure_ascii=False)
            count = tokens(answer) + int(think and answer != "a")
            usage = {"prompt_tokens": n, "completion_tokens": count, "total_tokens": n + count}
            if mode == "invalid":
                usage = {"total_tokens": -1}
            if mode == "missing":
                usage = None
            if mode == "partial":
                usage = {"prompt_tokens": n}
            if (
                body["stream"]
                and mode == "normal"
                and request.headers.get("x-hx-workspace") == "chat"
            ):
                return StreamingResponse(workspace_stream(body, n), media_type="text/event-stream")
            if body["stream"]:
                return StreamingResponse(stream(body, usage, mode), media_type="text/event-stream")
            message = {"role": "assistant", "content": answer}
            if think and answer != "a":
                message["reasoning_content"] = "th"
            result = {
                "id": "mock-chat",
                "object": "chat.completion",
                "model": spec.model_id,
                "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
            }
        elif path == "embed":
            texts = body["input"] if isinstance(body["input"], list) else [body["input"]]
            n = sum(2 + tokens(t) for t in texts)
            usage = {"prompt_tokens": n, "total_tokens": n}
            vector = [0.0] * (2560 if mode != "dimension" else 10)
            rows = [
                {"index": i, "embedding": vector, "object": "embedding"} for i in range(len(texts))
            ]
            if mode == "order":
                rows.reverse()
            if mode == "nan":
                return Response(b'{"data":[NaN]}', media_type="application/json")
            result = {"object": "list", "model": spec.model_id, "data": rows}
        else:
            docs = body["documents"]
            q = (tokens(body["query"]) + 1) * len(docs)
            d = sum(tokens(t) + 1 for t in docs)
            usage = {"query_tokens": q, "document_tokens": d, "total_tokens": q + d}
            rows = [
                {"index": len(docs) - 1 - i, "relevance_score": 1 - i / len(docs)}
                for i in range(body["top_n"])
            ]
            if mode == "order":
                rows.reverse()
            if mode == "index":
                rows[0]["index"] = len(docs)
            result = {"results": rows}
            if mode != "unreported":
                result["scored_document_count"] = len(docs)
        if usage and mode != "missing":
            result["usage"] = usage
        return result
    finally:
        controls.active -= 1
