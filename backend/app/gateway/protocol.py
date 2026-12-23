"""Strict request and response envelopes. No caller-controlled forwarding metadata."""

import json
import math
import re
import threading

import httpx

from .meter import Meter, template


class LocalVision(list):
    """Only created after server-side image decoding. JSON lists cannot carry this type."""


class Reject(Exception):
    def __init__(self, status, code, retry=None, layer=None):
        self.layer = layer
        super().__init__(code)
        self.status, self.code, self.retry = status, code, retry


def require(ok, code="invalid_request", status=400):
    if not ok:
        raise Reject(status, code)


def pairs(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError
    return obj


def parse(raw):
    return json.loads(
        raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=lambda _: bad_number()
    )


def bad_number():
    raise ValueError


def valid_text(t):
    return isinstance(t, str) and bool(t.strip()) and not re.search(r"[\ud800-\udfff]", t)


def number(v):
    return type(v) in (int, float) and abs(v) < 1e100 and math.isfinite(v)


def prompt_count(spec, body):
    if spec.tokenizer.implementation == "mock_pair_v1":
        return template(spec, body)[0]["input"], "simulated"
    require(spec.tokenizer.implementation == "vllm_tokenize", "tokenizer_unavailable", 503)
    payload = {k: body[k] for k in ("model", "messages", "chat_template_kwargs")}
    payload["add_generation_prompt"] = True
    reserve = getattr(spec.tokenizer, "reserve", None)
    if reserve is not None:
        reserve()
    try:
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=5) as client:
            r = client.post(spec.upstream_base_url + "/tokenize", json=payload)
            if r.status_code in (400, 413, 422):
                raise Reject(400, "template_rejected")
            require(r.status_code == 200, "tokenizer_unavailable", 503)
            value = r.json()
        n = value.get("count")
        require(
            type(n) is int and n > 0 and value.get("max_model_len") == spec.max_context_tokens,
            "tokenizer_unavailable",
            503,
        )
        return n, "upstream_template"
    except (AttributeError, httpx.HTTPError, ValueError):
        raise Reject(503, "tokenizer_unavailable") from None


def image_limit(spec):
    from .extract import LIMIT

    return min(5, getattr(spec, "image_count", LIMIT["image_count"]))


def multimodal(spec, msgs, channel, cancel=None):
    import base64

    from .attachments import worker
    from .extract import LIMIT, Invalid

    texts, clean = [], []
    pending = []
    count = 0
    for msg in msgs:
        content = msg["content"]
        if isinstance(content, str):
            texts.append(content)
            clean.append(msg)
            continue
        internal = channel == "playground" and isinstance(content, LocalVision)
        require(internal or channel == "api_key")
        require(msg["role"] == "user" and 0 < len(content) <= 32)
        parts = LocalVision()
        for part in content:
            require(isinstance(part, dict))
            if part.get("type") == "text":
                require(set(part) == {"type", "text"} and valid_text(part["text"]))
                texts.append(part["text"])
                parts.append(part)
                continue
            require(part.get("type") == "image_url" and set(part) == {"type", "image_url"})
            image = part["image_url"]
            require(type(image) is dict and set(image) == {"url"} and isinstance(image["url"], str))
            require(
                getattr(spec, "native_vision", False)
                and spec.tokenizer.implementation == "vllm_tokenize",
                "vision_disabled",
            )
            count += 1
            require(count <= image_limit(spec), "image_count")
            url = image["url"]
            header, sep, enc = url.partition(",")
            match = re.fullmatch(r"data:image/(png|jpeg|webp);base64", header)
            require(match and sep and enc, "invalid_image")
            require(len(enc) <= 4 * ((LIMIT["image_bytes"] + 2) // 3), "image_size", 413)
            if not internal:
                cancel = cancel or threading.Event()
                require(not cancel.is_set(), "client_disconnected", 499)
                try:
                    raw = base64.b64decode(enc, validate=True)
                    require(0 < len(raw) <= LIMIT["image_bytes"], "image_size", 413)

                except (ValueError, Invalid):
                    require(not cancel.is_set(), "client_disconnected", 499)
                    raise Reject(400, "invalid_image") from None
                require(not cancel.is_set(), "client_disconnected", 499)
            target = {"url": url}
            if not internal:
                pending.append((target, match[1], raw))
            parts.append({"type": "image_url", "image_url": target})
        clean.append(dict(msg, content=parts))
    if pending:
        require(not cancel.is_set(), "client_disconnected", 499)
        try:
            if len(pending) == 1:
                target, ext, raw = pending[0]
                target["url"] = worker("input." + ext, raw, cancel, True)["image"]
            else:
                manifest = [[ext, len(raw)] for _, ext, raw in pending]
                result = worker(manifest, b"".join(raw for _, _, raw in pending), cancel, True)
                for (target, _, _), url in zip(pending, result["images"], strict=True):
                    target["url"] = url
        except (ValueError, Invalid):
            require(not cancel.is_set(), "client_disconnected", 499)
            raise Reject(400, "invalid_image") from None
        require(not cancel.is_set(), "client_disconnected", 499)
    return clean, texts


def prepare(spec, data, limits, channel, estimate, snapshot=None, *, measurement=None, cancel=None):
    body = dict(data)
    require(set(body) <= set(spec.supported_parameters))
    kind = spec.model_type
    if kind == "llm":
        msgs = body.get("messages")
        require(
            type(msgs) is list
            and msgs
            and all(
                isinstance(m, dict)
                and set(m) == {"role", "content"}
                and m["role"] in spec.allowed_roles
                and (
                    valid_text(m["content"])
                    or (
                        isinstance(m["content"], list)
                        and (channel == "api_key" or isinstance(m["content"], LocalVision))
                    )
                )
                for m in msgs
            )
        )
        body["messages"], texts = multimodal(spec, msgs, channel, cancel)
        require(body.get("n", 1) == 1 and type(body.get("n", 1)) is int)
        maximum = min(spec.max_output_tokens, limits["max_output_tokens"])
        output = body.setdefault("max_tokens", maximum)
        require(type(output) is int and 0 < output <= maximum)
        for name in ("temperature", "top_p"):
            scale = getattr(spec, name)
            v = body.setdefault(name, scale.default)
            require(number(v) and scale.min <= v <= scale.max)
        stream = body.setdefault("stream", channel == "playground")
        require(type(stream) is bool and (not stream or spec.supports_stream))
        if stream and channel == "playground" and spec.supports_usage:
            body.setdefault("stream_options", {"include_usage": True})
        if "stream_options" in body:
            options = body["stream_options"]
            require(
                stream
                and spec.supports_usage
                and isinstance(options, dict)
                and set(options) == {"include_usage"}
                and type(options["include_usage"]) is bool
            )
        thinking = body.setdefault("chat_template_kwargs", {"enable_thinking": False})
        require(
            isinstance(thinking, dict)
            and set(thinking) == {"enable_thinking"}
            and type(thinking["enable_thinking"]) is bool
        )
        require(not thinking["enable_thinking"] or spec.thinking.allow_explicit)
    else:
        if kind == "embedding":
            value = body.get("input")
            texts = [value] if isinstance(value, str) else value
        else:
            texts = body.get("documents")
            require(valid_text(body.get("query")))
        require(
            type(texts) is list
            and 0 < len(texts) <= spec.max_batch_size
            and all(map(valid_text, texts))
        )
        if kind == "reranker":
            n = body.setdefault("top_n", min(spec.default_top_n, len(texts)))
            require(type(n) is int and 0 < n <= min(len(texts), spec.max_top_n))
            texts = [body["query"], *texts]
    require(
        sum(len(t.encode()) for t in texts) <= min(spec.max_input_bytes, limits["max_input_bytes"]),
        "input_too_large",
        413,
    )
    if spec.tokenizer.implementation == "rc2_lab_actual":
        # Only constructed by the isolated Linux benchmark profile.
        require(kind in {"embedding", "reranker"} and len(texts) <= 21)
        require(sum(len(t.encode()) for t in texts) <= 2560)
        return body, None, Meter(kind, mock_counting=False)
    if spec.tokenizer.implementation == "phase5_actual_only":
        # The isolated L profile accepts short interactive prompts. Never use
        # the offline tokenizer, including for unfinished or partial responses.
        require(len(texts) <= 7 and sum(len(t.encode()) for t in texts) <= 768)
        return body, None, Meter(kind, mock_counting=False)
    if spec.tokenizer.implementation == "unverified":
        # Only short fixed samples are allowed without a verified tokenizer/template.
        if kind == "llm":
            require(texts == ["Reply only with OK."])
            require(output <= (32 if thinking["enable_thinking"] else 64))
        elif kind == "embedding":
            require(body["input"] == ["apple", "banana"])
        else:
            require(texts == ["apple fruit", "car engine and wheels", "fresh apple fruit"])
        return body, None, Meter(kind, mock_counting=False)
    if kind == "llm":
        require(
            len(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode())
            <= spec.max_body_bytes,
            "payload_too_large",
            413,
        )
        # A snapshot is internal only, tied to a server-owned, immutable stage.
        count, method = (
            prompt_count(spec, body)
            if measurement is None
            else (measurement["prompt_tokens"], measurement["method"])
        )
        available = min(maximum, spec.max_context_tokens - count)
        require(available > 0, "context_limit")
        if "max_tokens" not in data:
            body["max_tokens"] = available
        require(body["max_tokens"] <= available, "context_limit")
        require(
            len(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode())
            <= spec.max_body_bytes,
            "payload_too_large",
            413,
        )
        if snapshot is not None:
            snapshot.update(
                prompt_tokens=count,
                max_tokens=available,
                method=method,
                context=spec.max_context_tokens,
            )
        if method == "upstream_template":
            return body, count + body["max_tokens"], Meter(kind, mock_counting=False)
    parts, context = template(spec, body)
    require(context <= spec.max_context_tokens, "context_limit")
    verified = estimate and spec.tokenizer.version == "0.2.0-offline.1"
    reserved = sum(parts.values()) + body.get("max_tokens", 0) if verified else None
    return body, reserved, Meter(kind, parts if verified else {})


def validate(spec, body, result, meter):
    def check(value):
        require(value, "upstream_protocol", 502)

    check(
        isinstance(result, dict)
        and "error" not in result
        and result.get("model", spec.model_id) == spec.model_id
    )
    if spec.model_type == "llm":
        choices = result.get("choices")
        check(isinstance(choices, list) and len(choices) == 1 and isinstance(choices[0], dict))
        msg = choices[0].get("message")
        check(
            isinstance(msg, dict)
            and msg.get("role") == "assistant"
            and (
                isinstance(msg.get("content"), str)
                or (
                    not meter.mock_counting
                    and body.get("chat_template_kwargs", {}).get("enable_thinking")
                    and msg.get("content") is None
                    and valid_text(msg.get("reasoning"))
                )
            )
        )
        check(choices[0].get("finish_reason") in ("stop", "length"))
        meter.finish = True
        meter.text(msg, None)
    elif spec.model_type == "embedding":
        data = result.get("data")
        count = 1 if isinstance(body["input"], str) else len(body["input"])
        check(type(data) is list and len(data) == count)
        for idx, item in enumerate(data):
            check(
                isinstance(item, dict) and type(item.get("index")) is int and item["index"] == idx
            )
            vector = item.get("embedding")
            check(
                type(vector) is list
                and len(vector) == spec.embedding_dimension
                and all(map(number, vector))
            )
        meter.counts["vector_count"] = count
    else:
        rows = result.get("results")
        check(isinstance(rows, list) and len(rows) == body["top_n"])
        seen = set()
        prev = math.inf
        for row in rows:
            check(isinstance(row, dict))
            idx, score = row.get("index"), row.get("relevance_score")
            check(
                type(idx) is int
                and 0 <= idx < len(body["documents"])
                and idx not in seen
                and number(score)
                and score <= prev
            )
            seen.add(idx)
            prev = score
        scored = result.get("scored_document_count")
        # Full coverage by distinct validated (index, score) pairs proves a score
        # for every input. A partial Top N result proves no such count.
        if (
            not meter.mock_counting
            and scored is None
            and seen == set(range(len(body["documents"])))
        ):
            scored = len(seen)
        if scored is not None:
            check(type(scored) is int and scored == len(body["documents"]))
            meter.counts["scored_document_count"] = scored
    meter.usage(result.get("usage"))


class Events:
    """Split on SSE line boundaries in bytes. Decode UTF-8 only at a complete event."""

    def __init__(self, meter, summary=None):
        self.summary = summary
        self.reason = None
        self.buf = bytearray()
        self.meter = meter
        self.start = 0

    def feed(self, raw, elapsed):
        self.buf.extend(raw)
        while match := re.compile(rb"\r?\n\r?\n|\r\r").search(self.buf, self.start):
            block = bytes(self.buf[: match.end()])
            del self.buf[: match.end()]
            self.start = 0
            require(len(block) <= 131072, "upstream_event_too_large", 502)
            lines = [
                line[5:].lstrip(b" ") for line in block.splitlines() if line.startswith(b"data:")
            ]
            data = b"\n".join(lines).strip()
            if data == b"[DONE]":
                require(self.meter.finish, "incomplete_stream", 502)
                self.meter.done = True
                yield block
                return
            if data:
                try:
                    obj = parse(data)
                except (ValueError, RecursionError):
                    raise Reject(502, "upstream_protocol") from None
                require(isinstance(obj, dict) and "error" not in obj, "upstream_protocol", 502)
                choices = obj.get("choices", [])
                require(isinstance(choices, list) and len(choices) <= 1, "upstream_protocol", 502)
                if choices:
                    c = choices[0]
                    require(
                        isinstance(c, dict) and isinstance(c.get("delta"), dict),
                        "upstream_protocol",
                        502,
                    )
                    if self.summary is not None:
                        chunk = c["delta"].get("content")
                        if isinstance(chunk, str):
                            self.summary.append(chunk)
                    self.meter.text(c["delta"], elapsed)
                    if c.get("finish_reason") in ("stop", "length"):
                        self.reason = c["finish_reason"]
                        self.meter.finish = True
                self.meter.usage(obj.get("usage"))
            yield block
        self.start = max(0, len(self.buf) - 3)
        require(len(self.buf) <= 131072, "upstream_event_too_large", 502)
