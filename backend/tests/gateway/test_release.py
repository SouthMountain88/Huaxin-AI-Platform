"""Release gates for the default output profile and SDK stream close ordering."""

import asyncio

import pytest

from app.core.model_config import load_model_config
from app.gateway.main import Exchange
from app.gateway.protocol import Reject, prepare
from tests.gateway.support import BODY, CHAT
from tests.gateway.test_protocol import record


def test_maximum_budget():
    spec = next(x for x in load_model_config().models if x.model_type == "llm")

    def check(count, cap=16384, **extra):
        data = {"model": spec.model_id, "messages": BODY["messages"], **extra}
        limits = {"max_input_bytes": 65536, "max_output_tokens": cap}
        measurement = {"method": "upstream_template", "prompt_tokens": count}
        body, reserved, _ = prepare(
            spec, data, limits, "playground", False, measurement=measurement
        )
        assert reserved == count + body["max_tokens"] <= 16384
        return body["max_tokens"]

    assert check(18) == 16366
    assert check(16000) == 384
    assert check(16383) == 1
    assert check(32, 768) == 768
    assert check(32, max_tokens=256) == 256
    with pytest.raises(Reject):
        check(16384)
    with pytest.raises(Reject):
        check(16383, max_tokens=2)


def test_sdk_close_on_done(inference, monkeypatch):
    client, engine, _, _, headers = inference
    original = Exchange.pump

    async def slow_close(self, *args):
        result = await original(self, *args)
        await asyncio.sleep(0.25)
        return result

    monkeypatch.setattr(Exchange, "pump", slow_close)
    data = BODY | {"stream": True, "stream_options": {"include_usage": True}}
    with client.stream("POST", CHAT, json=data, headers=headers) as response:
        assert next(line for line in response.iter_lines() if "[DONE]" in line)
    row = record(engine, response)
    assert row.status == "succeeded" and row.total_tokens == 8
