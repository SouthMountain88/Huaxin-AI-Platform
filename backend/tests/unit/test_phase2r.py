"""No real sockets. Exercise observed Phase 2-R contracts and isolation."""

import pytest
from sqlalchemy import create_engine

from app.core import phase2r
from app.core.model_config import ModelConfigError, load_model_config
from app.gateway import protocol
from app.gateway.main import build
from app.gateway.meter import Meter

LIMITS = {"max_output_tokens": 64, "max_input_bytes": 128}
CHAT = {"messages": [{"role": "user", "content": "Reply only with OK."}]}


def test_catalogues_do_not_interchange(tmp_path, monkeypatch):
    with pytest.raises(ModelConfigError):
        load_model_config(phase2r.FILE)
    other = tmp_path / "wrong.yaml"
    other.write_text(phase2r.FILE.read_text().replace("18310", "8000"))
    monkeypatch.setattr(phase2r, "FILE", other)
    with pytest.raises(ModelConfigError):
        phase2r.profile()
    with pytest.raises(RuntimeError):
        build(verification=True)
    with pytest.raises(RuntimeError):
        phase2r.check_database(create_engine("sqlite://"))


def test_real_profile_never_runs_mock_tokenizer(monkeypatch):
    def fail(*args):
        pytest.fail("no mock tokenization")

    monkeypatch.setattr(protocol, "template", fail)
    import app.gateway.meter as metering

    monkeypatch.setattr(metering.Counter, "add", fail)
    spec = phase2r.profile().models[0]
    _body, reserved, meter = protocol.prepare(spec, CHAT, LIMITS, "api_key", True)
    assert reserved is None
    meter.text({"reasoning": "x", "content": " "}, 1)
    assert meter.ttft is None
    meter.text({"content": "OK"}, 4)
    meter.usage({"prompt_tokens": 17})
    meter.finish = True
    result = meter.values(True)
    assert meter.ttft == 4 and result["input_tokens"] == 17
    assert result["total_tokens"] is None and result["token_source"] == "unknown"
    meter.usage({"prompt_tokens": 17, "completion_tokens": 2, "total_tokens": 19})
    assert meter.values(True)["total_tokens"] == 19


def test_thinking_length_and_sample_limits():
    spec = phase2r.profile().models[0]
    data = CHAT | {"chat_template_kwargs": {"enable_thinking": True}}
    with pytest.raises(protocol.Reject):
        protocol.prepare(spec, data, LIMITS, "api_key", False)
    body, _, meter = protocol.prepare(spec, data | {"max_tokens": 32}, LIMITS, "api_key", False)
    protocol.validate(
        spec,
        body,
        {
            "choices": [
                {
                    "finish_reason": "length",
                    "message": {"role": "assistant", "content": None, "reasoning": "x"},
                }
            ]
        },
        meter,
    )
    assert meter.values(True)["total_tokens"] is None
    with pytest.raises(protocol.Reject):
        protocol.prepare(
            spec, {"messages": [{"role": "user", "content": "other"}]}, LIMITS, "api_key", False
        )


def test_full_scores_vs_truncated_top_n():
    spec = phase2r.profile().models[2]
    rows = [{"index": 1, "relevance_score": 0.92535}, {"index": 0, "relevance_score": 0.00146}]
    for n, expected in ((2, 2), (1, None)):
        meter = Meter("reranker", mock_counting=False)
        protocol.validate(
            spec,
            {"documents": ["a", "b"], "top_n": n},
            {"results": rows[:n], "usage": {"prompt_tokens": 133, "total_tokens": 133}},
            meter,
        )
        d = meter.values(True)
        assert d["total_tokens"] == 133 and d["token_source"] == "actual"
        assert d["query_tokens"] is None and d["document_tokens"] is None
        assert d.get("scored_document_count") == expected
