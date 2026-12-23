"""Run via the owner's SSH stdin. Metadata only, no writes, inference, imports from the model, or CLI inspection."""

import hashlib
import http.client
import json
import re
from pathlib import Path


def get(path):
    conn = http.client.HTTPConnection("127.0.0.1", 8010, timeout=6)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        if resp.status != 200:
            raise RuntimeError("metadata unavailable")
        return json.loads(resp.read(4_000_000))
    finally:
        conn.close()


def inspect():
    (model,) = [v for v in get("/v1/models")["data"] if v["id"] == "qwen3.8-27b"]
    summary = {
        "id": model["id"],
        "context": model.get("max_model_len"),
        "version": get("/version").get("version"),
    }
    schema = get("/openapi.json")
    summary["tokenize"] = "/tokenize" in schema["paths"]
    summary["image_url_schema"] = "image_url" in json.dumps(schema.get("components", {}))
    root = Path(model.get("root") or "")
    if not root.is_absolute() or not root.is_dir():
        return summary | {"local_metadata": "model root unavailable"}
    root = root.resolve()

    def read(name):
        f = root / name
        if not f.is_file() or f.is_symlink() or f.stat().st_size > 16_000_000:
            return {}
        return json.loads(f.read_bytes())

    def safe(s):
        return s if isinstance(s, str) and re.fullmatch("[A-Za-z0-9_.-]{1,128}", s) else None

    cfg = read("config.json")
    summary.update(
        model_type=safe(cfg.get("model_type")),
        architecture=[safe(a) for a in cfg.get("architectures", [])],
        vision_config=bool(cfg.get("vision_config")),
        image_token_id=type(cfg.get("image_token_id")) is int,
    )
    for name in ("processor_config.json", "preprocessor_config.json"):
        item = read(name)
        summary[name] = {k: safe(item.get(k)) for k in ("processor_class", "image_processor_type")}
    tok = read("tokenizer_config.json")
    summary["tokenizer_class"] = safe(tok.get("tokenizer_class"))
    tmpl = root / "chat_template.jinja"
    data = (
        tmpl.read_bytes()
        if tmpl.is_file() and not tmpl.is_symlink() and tmpl.stat().st_size < 500000
        else str(tok.get("chat_template", "")).encode()
    )
    summary["template_sha256"] = hashlib.sha256(data).hexdigest() if data else None
    weights = read("model.safetensors.index.json").get("weight_map", {})
    visual = [
        v for k, v in weights.items() if re.search(r"(^|\.)(visual|vision_tower|vision_model)\.", k)
    ]
    summary["indexed_visual_tensors"] = len(visual) if weights else None
    summary["visual_shards_present"] = bool(visual) and all(
        re.fullmatch(r"[a-zA-Z0-9_.-]+\.safetensors", v) and (root / v).is_file()
        for v in set(visual)
    )
    return summary


def probe():
    import subprocess

    def command(*args):
        return subprocess.check_output(args, text=True, timeout=8).strip()

    unit = "huaxin-ai@llm"
    pid = int(command("systemctl", "show", unit, "-p", "MainPID", "--value"))
    info = inspect()
    info["service"] = command(
        "systemctl", "show", unit, "-p", "ActiveState,MainPID,NRestarts,FragmentPath,DropInPaths"
    )
    # Filter only named flags; never request Environment, ExecStart or the full argument list.
    pattern = r"^--(no-)?(language-model-only|limit-mm-per-prompt|tensor-parallel-size|gpu-memory-utilization|max-num-seqs|max-model-len|mm-processor-cache-gb|mm-encoder-tp-mode|skip-mm-profiling|enable-prefix-caching)(=|$)"

    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}

    def filtered(regex):
        return (
            subprocess.run(
                ["grep", "-azE", regex, f"/proc/{pid}/cmdline"],
                check=False,
                stdout=subprocess.PIPE,
                env=env,
            )
            .stdout.decode()
            .split("\0")
        )

    # Only match whitelisted flag/value pairs in the kernel argument stream.
    for flag in filtered(pattern):
        if not flag:
            continue
        key, _, value = flag.partition("=")
        if not value:
            proc = subprocess.run(
                [
                    "grep",
                    "-aoP",
                    r"(?:^|\x00)" + re.escape(key) + r"\x00\K[0-9.,{} :\x22a-z_-]+(?=\x00)",
                    f"/proc/{pid}/cmdline",
                ],
                check=False,
                stdout=subprocess.PIPE,
                env=env,
            )
            value = proc.stdout.decode().strip()
        if re.fullmatch(r"[0-9.]+|true|false|data|weights", value):
            info[key] = value
        elif key == "--limit-mm-per-prompt":
            info[key] = re.findall(r'(image|video|audio)"?\s*[:=]\s*(\d+)', value)
        else:
            info[key] = "present"
    info["gpu"] = command(
        "nvidia-smi",
        "--query-gpu=index,memory.total,memory.used,temperature.gpu,power.draw,utilization.gpu",
        "--format=csv,noheader",
    )
    c = http.client.HTTPConnection("127.0.0.1", 8010, timeout=5)
    c.request("GET", "/metrics")
    raw = c.getresponse().read(4000000).decode()
    info["metrics"] = re.findall(
        r"^vllm:(num_requests_running|num_requests_waiting|kv_cache_usage_perc|num_preemptions_total)(?:\{.*?\})?\s+([\d.eE+-]+)",
        raw,
        re.MULTILINE,
    )
    info["cache"] = re.findall(
        r'(num_gpu_blocks|block_size|gpu_memory_utilization|cache_dtype)="([0-9.a-z_]+)"', raw
    )[:8]
    info["kv_tokens"] = subprocess.run(
        ["journalctl", "--no-pager", "-u", unit, "-n", "2", "-g", "GPU KV cache size", "-o", "cat"],
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    ).stdout
    info["kv_tokens"] = re.findall(r"GPU KV cache size: ([0-9,]+)", info["kv_tokens"])
    return info


if __name__ == "__main__":
    try:
        print(json.dumps(probe()))
    except Exception as e:  # noqa: BLE001 - no raw metadata
        print(type(e).__name__)
