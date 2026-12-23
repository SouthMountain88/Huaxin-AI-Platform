"""Offline preparation. No SSH, DNS, database or inference on import or CLI."""

import json
from pathlib import Path

from app.control.examples import examples
from app.core.phase2r import ROUTES

CONFIG = Path(__file__).resolve().parents[1] / "configs" / "phase5.json"
TIERS = (1, 5, 10, 20, 30)
PATHS = ("direct", "gateway", "nginx")
LIMITS = {"A": (128, 256), "B": (2304, 300), "C": (64 + 2560 + 1024, 256), "D": (128, 256)}
# One application transaction. C always includes three sequential model calls.
WEB = (
    ("精准", False, "用一句中文解释什么是缓存。"),
    ("均衡", False, "合成会议纪要：甲组周二提交初稿，乙组周五复核。请提取行动项。"),
    ("均衡", False, "接上文，哪组复核？"),
    ("创意", True, "用 Markdown 表格展示 2 加 3，并附一行 Python 代码。"),
    ("均衡", False, "列举二十种颜色，每行一种。"),
)


def config():
    cfg = json.loads(CONFIG.read_text(encoding="utf8"))
    if (
        cfg["profile"] != "phase5_real"
        or cfg["authorization"] is not None
        or cfg["host"] != "127.0.0.1"
        or cfg["retries"] != 0
        or cfg["estimates"] is not False
        or [cfg[k] for k in ("gateway", "nginx", "management", "web", "lease")]
        != list(range(18580, 18585))
        or cfg["database"] != {"name": "huaxin_p5_verify", "port": 15435}
        or cfg["location"] != {"windows": [18310, 18311, 18312], "ubuntu": [8010, 8001, 8002]}
        or cfg["performance"]
        != {
            "tiers": list(TIERS),
            "warmup": 1,
            "waves": 2,
            "thinking_measured": 3,
            "deadline_seconds": 180,
        }
        or cfg["low"] != {"direct": 3, "gateway_examples": 12, "proxy": 3, "web": 5, "invalid": 1}
        or cfg["stop"]
        != {
            "temperature_c": 80,
            "kv_fraction": 0.9,
            "queue_growth_seconds": 10,
            "stale_seconds": 10,
            "first_text_seconds": 15,
            "response_seconds": 45,
        }
    ):
        raise ValueError("Unexpected Phase 5 profile")
    return cfg


def routes(location, link):
    cfg = config()
    if link not in PATHS or location not in cfg["location"]:
        raise ValueError("Unknown test route")
    result = {}
    for port, (kind, mid, _, _, _, _, path, _) in zip(
        cfg["location"][location], ROUTES, strict=True
    ):
        if link != "direct":
            port = cfg[link]
            if kind == "reranker":
                path = "/v1/rerank"
        result[kind] = (mid, f"http://127.0.0.1:{port}{path}")
    return result


def guide():
    for kind, (mid, url) in routes("windows", "gateway").items():
        base = "http://127.0.0.1:18580/v1"
        yield from examples(
            {
                "model_id": mid,
                "model_type": kind,
                "endpoint": url.removeprefix(base[:-3]),
                "max_output_tokens": 64,
                "timeout_seconds": 30,
                "thinking_supported": True,
            },
            base,
        )


def schedule():
    for workload in "ABCD":
        for tier in TIERS if workload != "D" else (1,):
            for link in PATHS:
                measured = 2 * tier if workload != "D" else 3
                yield {
                    "workload": workload,
                    "tier": tier,
                    "link": link,
                    "warmup": 1,
                    "measured": measured,
                    "calls": (measured + 1) * (3 if workload == "C" else 1),
                    "input_estimate": LIMITS[workload][0] * (measured + 1),
                    "output_cap": LIMITS[workload][1] * (measured + 1),
                }


def chat(prompt, limit=64, thinking=False):
    return {
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": limit,
        "stream": True,
        "stream_options": {"include_usage": True},
        "temperature": 0.7,
        "top_p": 0.9,
        "chat_template_kwargs": {"enable_thinking": thinking},
    }


def smoke():
    yield "llm", chat("Reply only with OK.")
    yield "embedding", {"input": ["apple", "banana"]}
    yield (
        "reranker",
        {
            "query": "apple fruit",
            "documents": ["car engine and wheels", "fresh apple fruit"],
            "top_n": 1,
        },
    )


def cases(workload, serial):
    # The same serial on each route produces the same synthetic source material.
    tag = f"样本{serial:03d}。"
    if workload == "C":
        query = tag + "哪天复核？"
        docs = [f"{i} 组周{('一二三四五')[i % 5]}复核。" for i in range(20)]
        yield "embedding", {"input": [query]}
        hits = yield "reranker", {"query": query, "documents": docs, "top_n": 5}
        prompt = (
            query
            + "仅依据以下五条记录，分点给出约两百字的排期建议。"
            + " ".join(docs[i] for i in hits)
        )
    elif workload == "B":
        # Calibrate the length with the reviewed tokenizer/template before real measurement.
        prompt = (
            tag
            + "仅依据下列合成数据，撰写约两百五十字的工作摘要。\n"
            + "\n".join(
                f"第{i}组完成{(serial + i) % 19}件，计划明天复核，进度正常。" for i in range(108)
            )
        )
    elif workload == "A":
        prompt = tag + "请用约两百字分点介绍如何组织一次读书分享会。"
    elif workload == "D":
        prompt = "用简短步骤解答：三组各有八个球，移走五个还剩多少？"
    else:
        raise ValueError("Unknown workload")
    yield "llm", chat(prompt, LIMITS[workload][1], workload == "D")


def manifest():
    rows = list(schedule())
    return {
        "mode": "offline_plan",
        "sent": 0,
        "low": config()["low"],
        "examples": [x["title"] for x in guide()],
        "web": len(WEB),
        "batches": rows,
        "totals": {
            k: sum(row[k] for row in rows)
            for k in ("calls", "input_estimate", "output_cap", "measured", "warmup")
        },
    }


if __name__ == "__main__":
    print(json.dumps(manifest(), ensure_ascii=False, indent=2))
