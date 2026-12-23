"""Observe the actual HTTP body received by the isolated upstream, not just UI state."""
from contextlib import closing

from app.gateway import mock

from .support import LLM
from .test_access import login
from .test_attachments import put
from .test_conversations import ask, send


def test_ui2_forwarding(inference, monkeypatch):
    _, db, *_ = inference
    client, *_ = login(db, "employee")
    seen = []

    def observe(handler):
        def capture(body, *args):
            seen.append(body)
            return handler(body, *args)
        return capture

    for name in ("stream", "workspace_stream"):
        monkeypatch.setattr(mock, name, observe(getattr(mock, name)))
    with closing(client):
        opts = {"temperature": 0.7, "top_p": 0.9}
        ordinary = opts | {"chat_template_kwargs": {"enable_thinking": False}}
        brief = opts | {"max_tokens": 256, "chat_template_kwargs": {"enable_thinking": True}}
        assert send(client, ask("Z" * 16250) | ordinary).is_success
        assert send(client, ask() | brief).is_success
        doc = put(client, ("合成资料\n" * 4000).encode()).json()
        assert send(client, ask("这是什么文档？") | brief | {"attachments": [{"id": doc["id"]}]}).is_success
    assert len(seen) == 3
    assert seen[0]["max_tokens"] == 16384 - 16253
    for body, expected in zip(seen, [ordinary, brief, brief], strict=True):
        assert body["model"] == LLM
        assert all(body[k] == v for k, v in expected.items())
