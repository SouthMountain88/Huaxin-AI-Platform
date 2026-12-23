"""Usage snapshots. Synthetic tokenization is restricted to the mock protocol."""

from dataclasses import dataclass, field

# The mock vocabulary contains all byte values and these non-overlapping merges.
# Chat role/start/end and pair separator are reserved tokens, no truncation.
MERGES = (b"ab", b"th", b"AI")
PARTS = {
    "llm": {"input": "prompt_tokens", "output": "completion_tokens"},
    "embedding": {"input": "prompt_tokens"},
    "reranker": {"query": "query_tokens", "document": "document_tokens"},
}


def encode_length(raw: bytes):
    return len(raw) - sum(raw.count(pair) for pair in MERGES)


def tokens(text):
    return encode_length(text.encode("utf-8"))


def template(spec, body):
    if spec.model_type == "llm":
        n = sum(2 + tokens(m["content"]) for m in body["messages"]) + 1
        return {"input": n}, n + body["max_tokens"]
    if spec.model_type == "embedding":
        texts = body["input"]
        counts = [tokens(t) + 2 for t in ([texts] if isinstance(texts, str) else texts)]
        return {"input": sum(counts)}, max(counts)
    query = tokens(body["query"]) + 1
    docs = [tokens(t) + 1 for t in body["documents"]]
    return {"query": query * len(docs), "document": sum(docs)}, query + max(docs)


def countable(value):
    return type(value) is int and 0 <= value <= 10**9


@dataclass
class Counter:
    count: int = 0
    tail: bytes = b""

    def add(self, fragment):
        data = fragment.encode("utf-8")
        if not data:
            return
        self.count += encode_length(data) - int(self.tail + data[:1] in MERGES and bool(self.tail))
        self.tail = data[-1:]


@dataclass
class Meter:
    kind: str
    estimates: dict = field(default_factory=dict)
    actual: dict = field(default_factory=dict)
    counts: dict = field(default_factory=dict)
    output: Counter = field(default_factory=Counter)
    reasoning: Counter = field(default_factory=Counter)
    visible: bool = True
    finish: bool = False
    done: bool = False
    ttft: int | None = None
    mock_counting: bool = True

    def usage(self, u):
        if not isinstance(u, dict):
            return
        fields = PARTS[self.kind]
        parts = {name: u[k] for name, k in fields.items() if countable(u.get(k))}
        total = u.get("total_tokens")
        if countable(total):
            if sum(parts.values()) > total or (
                len(parts) == len(fields) and sum(parts.values()) != total
            ):
                return
            parts["total"] = total
        elif len(parts) == len(fields):
            parts["total"] = sum(parts.values())
        # Usage snapshots are cumulative. A new snapshot replaces, never adds.
        if parts and ("total" in parts or "total" not in self.actual):
            self.actual = parts

    def text(self, delta, elapsed):
        if not isinstance(delta, dict):
            self.visible = False
            return
        if any(delta.get(k) for k in ("tool_calls", "function_call", "audio")):
            self.visible = False
        for key, counter in (("content", self.output), ("reasoning_content", self.reasoning)):
            value = delta.get(key)
            if value is None:
                continue
            if not isinstance(value, str):
                self.visible = False
            elif value:
                if self.ttft is None and (
                    self.mock_counting or (key == "content" and value.strip())
                ):
                    self.ttft = elapsed
                if self.mock_counting:
                    counter.add(value)

    def values(self, complete):
        out = dict(self.counts)
        fallback = self.estimates.copy() if complete or self.actual or self.ttft is not None else {}
        if not self.mock_counting:
            fallback = {}
        if complete and fallback and self.kind == "llm" and self.visible and self.finish:
            fallback["output"] = self.output.count + self.reasoning.count
        for part in PARTS[self.kind]:
            v = self.actual.get(part, fallback.get(part))
            out[part + "_tokens"] = v
            out[part + "_source"] = (
                "actual" if part in self.actual else ("estimated" if v is not None else "unknown")
            )
        total = self.actual.get("total")
        source = "actual" if total is not None else "unknown"
        if total is None and all(out[k + "_tokens"] is not None for k in PARTS[self.kind]):
            total = sum(out[k + "_tokens"] for k in PARTS[self.kind])
            source = (
                "estimated"
                if any(out[k + "_source"] == "estimated" for k in PARTS[self.kind])
                else "actual"
            )
        return out | {"total_tokens": total, "token_source": source}
