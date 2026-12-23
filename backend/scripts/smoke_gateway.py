"""Use only a disposable local Key. Do not print inputs, responses or credentials."""

from getpass import getpass

import httpx


def run():
    secret = getpass("本机测试 Key（输入不回显）: ")
    with httpx.Client(
        base_url="http://127.0.0.1:18280/v1/",
        trust_env=False,
        timeout=20,
        headers={"Authorization": "Bearer " + secret},
    ) as c:
        catalog = c.get("models")
        catalog.raise_for_status()
        print("Visible models:", len(catalog.json()["data"]))
        for path, payload in (
            (
                "chat/completions",
                {
                    "model": "qwen3.8-27b",
                    "messages": [{"role": "user", "content": "test"}],
                    "max_tokens": 8,
                },
            ),
            ("embeddings", {"model": "qwen3-embedding-4b", "input": ["a", "b"]}),
            (
                "rerank",
                {"model": "qwen3-reranker-0.6b", "query": "a", "documents": ["a", "b"], "top_n": 1},
            ),
        ):
            r = c.post(path, json=payload)
            print(path, r.status_code, r.headers.get("x-request-id"))
            r.raise_for_status()
            if path == "embeddings":
                print("Dimensions:", len(r.json()["data"][0]["embedding"]))
            if path == "chat/completions":
                with c.stream(
                    "POST",
                    path,
                    json=payload | {"stream": True, "stream_options": {"include_usage": True}},
                ) as response:
                    response.raise_for_status()
                    print(
                        "SSE done:", any(line == "data: [DONE]" for line in response.iter_lines())
                    )


if __name__ == "__main__":
    run()
