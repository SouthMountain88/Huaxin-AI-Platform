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


if __name__ == "__main__":
    try:
        print(json.dumps(inspect(), ensure_ascii=True))
    except Exception as exc:  # noqa: BLE001 - keep server details private
        print("Metadata unavailable:", type(exc).__name__)
