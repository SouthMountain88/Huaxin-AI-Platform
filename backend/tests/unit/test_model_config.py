import socket
from pathlib import Path

import pytest
import yaml

from app.core.model_config import (
    DEFAULT_MODEL_CONFIG,
    ModelConfigError,
    load_model_config,
    validate_model_registry,
)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def reject_network(*args, **kwargs):
        pytest.fail("configuration validation must not resolve hosts or connect to a service")

    monkeypatch.setattr(socket, "getaddrinfo", reject_network)
    monkeypatch.setattr(socket.socket, "connect", reject_network)


@pytest.fixture
def document():
    return yaml.safe_load(DEFAULT_MODEL_CONFIG.read_text(encoding="utf-8"))


def write_document(tmp_path: Path, document: dict) -> Path:
    path = tmp_path / "models.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return path


@pytest.fixture
def registry():
    return [
        {
            "model_id": "qwen3.8-27b",
            "display_name": "Qwen3.8-27B-FP8",
            "model_type": "llm",
            "service_ref": "huaxin-ai@llm",
            "endpoint": "/v1/chat/completions",
        },
        {
            "model_id": "qwen3-embedding-4b",
            "display_name": "Qwen3-Embedding-4B",
            "model_type": "embedding",
            "service_ref": "huaxin-ai@embedding",
            "endpoint": "/v1/embeddings",
        },
        {
            "model_id": "qwen3-reranker-0.6b",
            "display_name": "Qwen3-Reranker-0.6B",
            "model_type": "reranker",
            "service_ref": "huaxin-ai@reranker",
            "endpoint": "/v1/rerank",
        },
    ]


def test_load_complete_offline_example(tmp_path, monkeypatch, registry):
    monkeypatch.chdir(tmp_path)
    config = load_model_config()
    assert config.schema_version == 1
    assert "offline" in config.config_version
    assert all(model.upstream_path.startswith("/offline/") for model in config.models)
    llm, embedding, reranker = config.models
    assert llm.thinking.default is False
    assert llm.max_output_tokens <= llm.max_context_tokens
    assert embedding.embedding_dimension > 0
    assert reranker.default_top_n <= reranker.max_top_n <= reranker.max_batch_size
    validate_model_registry(config, reversed(registry))
    registry[0]["max_concurrency"] = 5
    validate_model_registry(config, registry)


def test_capability_limits_come_from_file(tmp_path, document):
    document["models"][1]["max_batch_size"] = 7
    document["models"].reverse()
    config = load_model_config(write_document(tmp_path, document))
    assert config.models[1].max_batch_size == 7


@pytest.mark.parametrize("version", [True, "1", 1.0, 0, 2, None])
def test_schema_version_is_strict(tmp_path, document, version):
    document["schema_version"] = version
    with pytest.raises(ModelConfigError):
        load_model_config(write_document(tmp_path, document))


@pytest.mark.parametrize("change", ["missing", "extra", "duplicate", "missing_key", "unknown_key"])
def test_catalogue_is_all_or_nothing(tmp_path, document, change):
    entries = document["models"]
    if change == "missing":
        entries.pop()
    elif change == "extra":
        entries.append(entries[0].copy())
    elif change == "duplicate":
        entries[1] = entries[0].copy()
    elif change == "missing_key":
        del entries[2]["tokenizer"]["version"]
    else:
        document["unrecognized"] = True
    with pytest.raises(ModelConfigError):
        load_model_config(write_document(tmp_path, document))


@pytest.mark.parametrize(
    "index, field, value",
    [
        (0, "model_id", "qwen3-embedding-4b"),
        (0, "model_type", "other"),
        (1, "display_name", "renamed"),
        (1, "service_ref", "huaxin-ai@llm"),
        (2, "endpoint", "/v1/embeddings"),
        (0, "upstream_base_url", "http://127.0.0.1:8000"),
        (1, "upstream_base_url", "http://127.0.0.1:18080"),
        (2, "upstream_base_url", "http://127.0.0.1:18081"),
        (1, "upstream_base_url", "http://127.0.0.1:8010"),
        (2, "upstream_base_url", "http://example.invalid:8002"),
        (2, "upstream_base_url", "http://user:sentinel@127.0.0.1:8002"),
        (1, "upstream_base_url", "http://127.0.0.1:8001/redirect"),
        (0, "upstream_path", "/offline/../admin"),
        (1, "upstream_path", "//example.invalid/sentinel"),
        (2, "upstream_path", "/offline/rank?key=sentinel"),
        (2, "health_path", "/offline/rank"),
        (1, "tokenizer.name", "${TOKENIZER}"),
        (0, "tokenizer.version", "TBD"),
        (1, "tokenizer.version", ""),
        (2, "tokenizer", None),
        (1, "max_concurrency", 10),
        (2, "max_output_tokens", 10),
        (0, "embedding_dimension", 16),
        (0, "max_body_bytes", 0),
        (1, "max_input_bytes", 131073),
        (2, "max_response_bytes", -1),
        (0, "max_output_tokens", 16385),
        (1, "embedding_dimension", 1024),
        (2, "gpu_indices", [3]),
        (1, "supported_parameters", ["url"]),
        (0, "upstream_base_url", "http://127.0.0.1:8010"),
        (0, "allowed_roles", ["user", "user"]),
        (0, "content_types", ["image"]),
        (0, "temperature.default", 3),
        (0, "temperature.min", -1),
        (0, "top_p.max", 1.1),
        (0, "top_p.min", 0),
        (0, "thinking.default", True),
        (0, "thinking.default", 0),
        (0, "supports_stream", "false"),
        (1, "embedding_dimension", True),
        (1, "max_batch_size", "4"),
        (2, "max_top_n", 33),
        (2, "default_top_n", 17),
        (2, "connect_timeout_seconds", 31),
        (1, "read_timeout_seconds", 31),
        (0, "total_timeout_seconds", float("inf")),
        (1, "connect_timeout_seconds", 0),
        (2, "max_batch_size", None),
        (1, "tokenizer.sentinel", "sentinel"),
    ],
)
def test_invalid_model_rejects_entire_file(tmp_path, document, index, field, value):
    target = document["models"][index]
    *parents, key = field.split(".")
    for parent in parents:
        target = target[parent]
    target[key] = value
    with pytest.raises(ModelConfigError) as error:
        load_model_config(write_document(tmp_path, document))
    assert "sentinel" not in str(error.value)


@pytest.mark.parametrize(
    "before, after",
    [
        ("schema_version: 1", "schema_version: 1\nschema_version: 1"),
        ("    max_batch_size: 32", "    max_batch_size: 1\n    max_batch_size: 32"),
        ("{min: 0.0,", "{min: 0.1, min: 0.0,"),
        ("schema_version: 1", "---\nschema_version: 1\n---"),
        ("schema_version: 1", "schema_version: !sentinel 1"),
        ("schema_version: 1", "schema_version: &ref 1"),
        ("supports_stream: true", "supports_stream: !!bool sentinel"),
        ("supports_stream: true", "supports_stream: yes"),
        ("schema_version: 1", "schema_version: [sentinel"),
        ('config_version: "0.2.0-offline.1"', 'config_version: "${VERSION}"'),
    ],
)
def test_reject_invalid_yaml_or_version(tmp_path, before, after):
    source = DEFAULT_MODEL_CONFIG.read_text(encoding="utf-8")
    assert before in source
    path = tmp_path / "models.yaml"
    path.write_text(source.replace(before, after, 1), encoding="utf-8")
    with pytest.raises(ModelConfigError) as error:
        load_model_config(path)
    assert "sentinel" not in str(error.value)


def test_missing_file_does_not_fall_back(tmp_path):
    with pytest.raises(ModelConfigError):
        load_model_config(tmp_path / "missing.yaml")


@pytest.mark.parametrize(
    "change",
    [
        "model_id",
        "model_type",
        "display_name",
        "service_ref",
        "endpoint",
        "extra",
        "duplicate",
        "missing",
    ],
)
def test_registry_conflict_rejected(registry, change):
    if change == "extra":
        registry.append(registry[0].copy())
    elif change == "duplicate":
        registry[1] = registry[0].copy()
    elif change == "missing":
        registry.pop()
    else:
        registry[0][change] = "sentinel"
    with pytest.raises(ModelConfigError) as error:
        validate_model_registry(load_model_config(), registry)
    assert "sentinel" not in str(error.value)
