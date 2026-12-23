"""Explicit, loopback-only Phase 2-R verification profile. Never selected by normal startup."""

from pathlib import Path
from types import SimpleNamespace

import yaml
from sqlalchemy import text

from .model_config import ModelConfigError, _ModelLoader

FILE = Path(__file__).resolve().parents[2] / "configs" / "models.phase2r.yaml"
DB = "huaxin_p2_verify"
# Each service is identified by the model catalogue, not by overlapping OpenAPI paths.
ROUTES = (
    ("llm", "qwen3.8-27b", "Qwen3.8-27B-FP8", (0, 1), 18310, 8010, "/v1/chat/completions", 16384),
    (
        "embedding",
        "qwen3-embedding-4b",
        "Qwen3-Embedding-4B",
        (2,),
        18311,
        8001,
        "/v1/embeddings",
        8192,
    ),
    ("reranker", "qwen3-reranker-0.6b", "Qwen3-Reranker-0.6B", (2,), 18312, 8002, "/rerank", 8192),
)


def profile():
    """Require the entire reviewed snapshot. No user-provided destinations or paths."""
    data = yaml.load(FILE.read_text(encoding="utf8"), Loader=_ModelLoader)
    expected = {
        "profile": "phase2r",
        "schema_version": 1,
        "config_version": "0.2.0-r.1",
        "server_version": "0.34.0",
        "ssh_host": "192.168.10.100",
        "bind_host": "127.0.0.1",
        "gateway_port": 18290,
        "instance_guard_port": 18294,
        "database": {"port": 15434, "role": DB, "name": DB},
        "limits": {
            "requests_total": 10,
            "concurrent": 1,
            "retries": 0,
            "redirects": False,
            "trust_env": False,
            "estimates": False,
            "key_lifetime_minutes": 15,
            "ordinary_output_tokens": 64,
            "thinking_output_tokens": 32,
            "include_usage": True,
        },
        "routes": [],
    }
    models = []
    for kind, mid, name, gpus, port, remote, path, ctx in ROUTES:
        endpoint = "/v1/rerank" if kind == "reranker" else path
        service = "huaxin-ai@" + kind
        route = {
            "model_id": mid,
            "service": service,
            "forwarded_port": port,
            "remote_port": remote,
            "endpoint": endpoint,
            "upstream_path": path,
            "max_model_len": ctx,
        }
        if kind == "embedding":
            route["expected_dimension"] = 2560
        expected["routes"].append(route)
        params = {
            "llm": "model messages stream temperature top_p max_tokens stream_options chat_template_kwargs",
            "embedding": "model input",
            "reranker": "model query documents top_n",
        }
        models.append(
            SimpleNamespace(
                model_id=mid,
                model_type=kind,
                display_name=name,
                service_ref=service,
                gpu_indices=gpus,
                endpoint=endpoint,
                upstream_path=path,
                upstream_base_url=f"http://127.0.0.1:{port}",
                supported_parameters=params[kind].split(),
                max_context_tokens=ctx,
                max_input_bytes=128,
                max_body_bytes=2048,
                max_response_bytes=1048576,
                connect_timeout_seconds=3,
                read_timeout_seconds=20,
                total_timeout_seconds=30,
                tokenizer=SimpleNamespace(implementation="unverified"),
                allowed_roles=("user",),
                temperature=SimpleNamespace(min=0, max=0, default=0.0),
                top_p=SimpleNamespace(min=1, max=1, default=1.0),
                supports_stream=True,
                supports_usage=True,
                thinking=SimpleNamespace(allow_explicit=True),
                max_output_tokens=64,
                max_batch_size=2,
                embedding_dimension=2560,
                max_top_n=2,
                default_top_n=2,
            )
        )
    if data != expected:
        raise ModelConfigError("Phase 2-R verification catalogue mismatch")
    return SimpleNamespace(profile="phase2r", models=tuple(models))


def check_database(engine):
    url = engine.url
    if (
        (url.drivername, url.host, url.port, url.database, url.username)
        != ("postgresql+psycopg", "127.0.0.1", 15434, DB, DB)
        or url.query
        or not url.password
    ):
        raise RuntimeError("Dedicated verification database required")
    with engine.connect() as c:
        row = c.execute(
            text(
                "select current_database(), current_user, global_max_concurrency from system_settings where id=1"
            )
        ).one()
        if tuple(row) != (DB, DB, 1):
            raise RuntimeError("Invalid verification database or concurrency")
