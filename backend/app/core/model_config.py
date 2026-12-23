"""Offline validation of the complete Phase 2 mock model catalogue. No service or DB access."""

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Annotated, Literal, Self

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveFloat,
    PositiveInt,
    ValidationError,
    model_validator,
)

DEFAULT_MODEL_CONFIG = Path(__file__).resolve().parents[2] / "configs" / "models.yaml"
_REGISTRY_FIELDS = ("model_id", "display_name", "model_type", "service_ref", "endpoint")


class ModelConfigError(ValueError):
    """Startup error that never includes file contents or registry values."""


class _ModelLoader(yaml.SafeLoader):
    """Reject implicit overrides before PyYAML can silently discard a key."""

    def compose_node(self, parent, index):
        event = self.peek_event()
        if event.anchor is not None or event.tag is not None:
            raise yaml.YAMLError("anchors, aliases and explicit tags are unsupported")
        node = super().compose_node(parent, index)
        # PyYAML also turns unquoted yes/no/on/off into booleans under YAML 1.1.
        if node.tag == "tag:yaml.org,2002:bool" and node.value.lower() not in {"true", "false"}:
            raise yaml.YAMLError("expected true or false")
        return node

    def construct_mapping(self, node, deep=False):
        if not isinstance(node, yaml.MappingNode):
            raise yaml.YAMLError("expected mapping")
        result = {}
        for key, value in node.value:
            if key.tag != "tag:yaml.org,2002:str" or key.value in result:
                raise yaml.YAMLError("invalid or duplicate key")
            result[key.value] = self.construct_object(value, deep=deep)
        return result


class _StrictModel(BaseModel):
    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", allow_inf_nan=False, hide_input_in_errors=True
    )


_Version = Annotated[
    str, Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9]+(\.[A-Za-z0-9]+)*)?$")
]


class Tokenizer(_StrictModel):
    implementation: Literal["mock_pair_v1"]
    name: str
    version: _Version


class SamplingRange(_StrictModel):
    min: float = Field(ge=0)
    max: float = Field(gt=0)
    default: float

    @model_validator(mode="after")
    def check_range(self) -> Self:
        if not self.min <= self.default <= self.max:
            raise ValueError("default outside sampling range")
        return self


class Thinking(_StrictModel):
    allow_explicit: bool
    parameter: Literal["chat_template_kwargs.enable_thinking"]
    default: bool

    @model_validator(mode="after")
    def require_off_by_default(self) -> Self:
        if self.default:
            raise ValueError("thinking must default to off")
        return self


# Exact literals bind each identity to one distinct external route and one offline
# fixture. Real internal paths require a reviewed replacement in Phase 2.
class _Model(_StrictModel):
    gpu_indices: tuple[int, ...] = Field(strict=False)
    supported_parameters: tuple[str, ...] = Field(strict=False)
    max_context_tokens: PositiveInt
    health_path: Literal["/offline/health"]
    max_body_bytes: PositiveInt
    max_input_bytes: PositiveInt
    max_response_bytes: PositiveInt
    tokenizer: Tokenizer
    connect_timeout_seconds: PositiveFloat
    read_timeout_seconds: PositiveFloat
    total_timeout_seconds: PositiveFloat

    @model_validator(mode="after")
    def check_limits(self) -> Self:
        if self.max_input_bytes > self.max_body_bytes:
            raise ValueError("input limit exceeds body limit")
        if (
            max(self.connect_timeout_seconds, self.read_timeout_seconds)
            > self.total_timeout_seconds
        ):
            raise ValueError("stage timeout exceeds total timeout")
        return self


class LLM(_Model):
    model_type: Literal["llm"]
    model_id: Literal["qwen3.8-27b"]
    display_name: Literal["Qwen3.8-27B-FP8"]
    service_ref: Literal["huaxin-ai@llm"]
    endpoint: Literal["/v1/chat/completions"]
    upstream_base_url: Literal["http://127.0.0.1:18210"]
    upstream_path: Literal["/offline/chat"]
    max_output_tokens: PositiveInt
    allowed_roles: tuple[Literal["system", "user", "assistant"], ...] = Field(
        min_length=1, strict=False
    )
    content_types: tuple[Literal["text"]] = Field(strict=False)
    temperature: SamplingRange
    top_p: SamplingRange
    supports_stream: bool
    deployment: Literal["internal", "external", "unknown"] = "unknown"
    supports_usage: bool
    thinking: Thinking

    @model_validator(mode="after")
    def check_chat(self) -> Self:
        if self.max_output_tokens > self.max_context_tokens:
            raise ValueError("output exceeds context")
        if self.top_p.min <= 0 or self.top_p.max > 1:
            raise ValueError("invalid top_p bounds")
        if "user" not in self.allowed_roles or len(set(self.allowed_roles)) != len(
            self.allowed_roles
        ):
            raise ValueError("invalid message roles")
        return self


class Embedding(_Model):
    model_type: Literal["embedding"]
    model_id: Literal["qwen3-embedding-4b"]
    display_name: Literal["Qwen3-Embedding-4B"]
    service_ref: Literal["huaxin-ai@embedding"]
    endpoint: Literal["/v1/embeddings"]
    upstream_base_url: Literal["http://127.0.0.1:18210"]
    upstream_path: Literal["/offline/embed"]
    max_batch_size: PositiveInt
    embedding_dimension: Literal[2560]


class Reranker(_Model):
    model_type: Literal["reranker"]
    model_id: Literal["qwen3-reranker-0.6b"]
    display_name: Literal["Qwen3-Reranker-0.6B"]
    service_ref: Literal["huaxin-ai@reranker"]
    endpoint: Literal["/v1/rerank"]
    upstream_base_url: Literal["http://127.0.0.1:18210"]
    upstream_path: Literal["/offline/rank"]
    max_batch_size: PositiveInt
    max_top_n: PositiveInt
    default_top_n: PositiveInt

    @model_validator(mode="after")
    def check_top_n(self) -> Self:
        if not self.default_top_n <= self.max_top_n <= self.max_batch_size:
            raise ValueError("invalid Top N bounds")
        return self


ModelSpec = Annotated[LLM | Embedding | Reranker, Field(discriminator="model_type")]


class ModelConfig(_StrictModel):
    profile: Literal["local_mock"]
    schema_version: int = Field(ge=1, le=1)
    config_version: _Version
    models: tuple[ModelSpec, ...] = Field(min_length=3, max_length=3, strict=False)

    @model_validator(mode="after")
    def check_catalogue(self) -> Self:
        if len({model.model_id for model in self.models}) != 3:
            raise ValueError("each registered model must appear once")
        parameters = {
            "llm": [
                "model",
                "messages",
                "stream",
                "temperature",
                "top_p",
                "max_tokens",
                "n",
                "stream_options",
                "chat_template_kwargs",
            ],
            "embedding": ["model", "input"],
            "reranker": ["model", "query", "documents", "top_n"],
        }
        for m in self.models:
            if (
                list(m.gpu_indices) != ([0, 1] if m.model_type == "llm" else [2])
                or list(m.supported_parameters) != parameters[m.model_type]
            ):
                raise ValueError("unsupported mock capabilities")
        if any(model.tokenizer.name != model.model_id for model in self.models):
            raise ValueError("tokenizer does not match model")
        return self


def load_model_config(path: Path | None = None) -> ModelConfig:
    """Load one local YAML document or fail the entire snapshot. Never contact upstreams."""
    source = DEFAULT_MODEL_CONFIG if path is None else path
    try:
        data = yaml.load(source.read_text(encoding="utf-8"), Loader=_ModelLoader)
    except OSError:
        raise ModelConfigError("Cannot read model configuration") from None
    except (yaml.YAMLError, ValueError, RecursionError, OverflowError):
        raise ModelConfigError("Invalid model configuration YAML") from None

    try:
        return ModelConfig.model_validate(data)
    except ValidationError as exc:
        # Unknown keys and union tags may themselves contain secrets. Never echo them.
        error = exc.errors(include_input=False, include_context=False, include_url=False)[0]
        location = error["loc"]
        if error["type"] == "extra_forbidden":
            location = location[:-1]
        field = ".".join(map(str, location)) or "document"
        raise ModelConfigError(
            f"Invalid model configuration at {field} ({error['type']})"
        ) from None


def validate_model_registry(config: ModelConfig, rows: Iterable[Mapping[str, object]]) -> None:
    """Check a caller-provided registry snapshot without modifying it or reading policy values."""
    expected = {model.model_id: model for model in config.models}
    for row in rows:
        model_id = row.get("model_id")
        model = expected.pop(model_id, None) if isinstance(model_id, str) else None
        if (
            model is not None
            and "gpu_indices" in row
            and tuple(row["gpu_indices"]) != model.gpu_indices
        ):
            raise ModelConfigError("GPU assignment mismatch")
        if model is None or any(row.get(key) != getattr(model, key) for key in _REGISTRY_FIELDS):
            raise ModelConfigError("Model registry does not match static configuration")
    if expected:
        raise ModelConfigError("Incomplete model registry")
