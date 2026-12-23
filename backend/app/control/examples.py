"""Copyable examples, generated only from the server's validated catalogue."""

import json


def examples(row, base):
    mid = row["model_id"]
    kind = row["model_type"]
    path = row["endpoint"].removeprefix("/v1")
    limit = row["timeout_seconds"] + 5
    items = []

    def add(title, code, lang="python"):
        items.append({"title": title, "code": code, "lang": lang})

    sdk = f"""import os, httpx
from typing import Any
from openai import OpenAI

client = OpenAI(
    api_key=os.environ["HUAXIN_API_KEY"],
    base_url="{base}", max_retries=0, timeout={limit},
    http_client=httpx.Client(trust_env=False, timeout={limit}),
)
"""
    if kind == "llm":
        messages = [{"role": "user", "content": "Reply only with OK."}]
        size = min(64, row["max_output_tokens"])
        body = {"model": mid, "messages": messages, "max_tokens": size}
        result = "print(reply.choices[0].message.content, reply.usage)"
        call = f'client.chat.completions.create(\n    model="{mid}", max_tokens={size},\n'
        start = sdk + "reply = " + call + f"    messages={messages!r},\n"
        add("SDK 普通对话", start + ")\n" + result)
        add(
            "SDK 流式",
            sdk
            + "with "
            + call
            + f"""    messages={messages!r},
    stream=True, stream_options={{"include_usage": True}},
) as stream:
    for chunk in stream:
        if chunk.choices:
            print(chunk.choices[0].delta.content or "", end="", flush=True)
        if chunk.usage is not None:
            print(chunk.usage)""",
        )
        add(
            "SDK 多轮",
            sdk
            + "reply = "
            + call
            + """    messages=[
        {"role": "user", "content": "1+1?"},
        {"role": "assistant", "content": "2"},
        {"role": "user", "content": "Add one."},
    ],
)
"""
            + result,
        )
        if row["thinking_supported"]:
            add(
                "SDK Thinking",
                start
                + """    extra_body={"chat_template_kwargs": {"enable_thinking": True}},
)
msg = reply.choices[0].message
print(getattr(msg, "reasoning", None) or getattr(msg, "reasoning_content", None))
"""
                + result,
            )
        parse = 'print(data["choices"][0]["message"]["content"])'
    elif kind == "embedding":
        body = {"model": mid, "input": ["apple", "banana"]}
        parse = """for item in data["data"]:
    print(item["index"], len(item["embedding"]))"""
        for title, value in [("SDK 单条", "apple"), ("SDK 批量", body["input"])]:
            add(
                title,
                sdk
                + f"""data = client.post("{path}", cast_to=dict[str, Any],
    body={{"model": "{mid}", "input": {value!r}}})
{parse}
print(data.get("usage"))""",
            )
    else:
        body = {
            "model": mid,
            "query": "apple fruit",
            "documents": ["car engine and wheels", "fresh apple fruit"],
            "top_n": 1,
        }
        parse = """for item in data["results"]:
    print(item["index"], item["relevance_score"])
print(data.get("scored_document_count", "unknown"))"""
    add(
        "Python HTTPX",
        f"""import os, httpx

key = os.environ["HUAXIN_API_KEY"]
with httpx.Client(timeout={limit}, trust_env=False) as client:
    response = client.post(
        "{base}{path}",
        headers={{"Authorization": f"Bearer {{key}}"}},
        json={body!r},
    )
    response.raise_for_status()
    data = response.json()
{parse}
print(data.get("usage"))""",
    )
    add(
        "cURL",
        f"""curl -q --fail --silent --show-error --noproxy '*' --max-time {limit} --variable %HUAXIN_API_KEY --expand-header 'Authorization: Bearer {{{{HUAXIN_API_KEY}}}}' --json '{json.dumps(body)}' '{base}{path}'""",
        "bash",
    )
    return items
