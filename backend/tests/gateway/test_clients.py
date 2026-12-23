from typing import Any

"""No credential in argv or files. All clients use only the local gateway."""
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from threading import Event
from zoneinfo import ZoneInfo

import httpx
from openai import OpenAI
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.control.shared import now
from app.db.models import ApiRequestLog as Log
from app.db.models import AuditLog, QuotaPolicy
from app.gateway.mock import controls

from .support import BASE, BODY, CHAT, EMBED, LLM, RERANK, SORT, VEC, add_key
from .test_access import login
from .test_budget import wait_for


def test_sdk(inference):
    _, _, _, _, h = inference
    with OpenAI(
        api_key=h["Authorization"].split()[1],
        base_url=BASE + "/v1",
        max_retries=0,
        http_client=httpx.Client(trust_env=False),
    ) as sdk:
        assert len(sdk.models.list().data) == 3
        result = sdk.chat.completions.create(**BODY)
        assert result.choices[0].message.content == "华ab"
        with sdk.chat.completions.create(
            **BODY, stream=True, stream_options={"include_usage": True}
        ) as stream:
            chunks = list(stream)
        assert chunks[-1].usage.total_tokens == 8
        vectors = sdk.post("/embeddings", body=EMBED, cast_to=dict[str, Any])
        assert len(vectors["data"][0]["embedding"]) == 2560
        assert len(sdk.post("/rerank", body=RERANK, cast_to=dict[str, Any])["results"]) == 2


def test_curl(inference):
    _, _, _, _, h = inference
    config = ('header = "Authorization: ' + h["Authorization"] + '"\n').encode()
    for path, payload in (
        ("/v1/models", None),
        (CHAT, BODY),
        (CHAT, BODY | {"stream": True}),
        (VEC, EMBED),
        (SORT, RERANK),
    ):
        args = [
            "curl",
            "-q",
            "--silent",
            "--noproxy",
            "*",
            "--max-time",
            "12",
            "--fail",
            "--config",
            "-",
            BASE + path,
        ]
        if payload:
            args += ["--json", json.dumps(payload)]
        result = subprocess.run(args, input=config, capture_output=True, timeout=16, check=True)
        if payload and payload.get("stream"):
            assert b"[DONE]" in result.stdout
        else:
            assert json.loads(result.stdout)


def test_quota_layers_and_reporting(inference):
    c, db, _, _, _ = inference
    person, uid, kid, h = login(db, "employee")
    with closing(person):
        with Session(db) as s, s.begin():
            s.add(QuotaPolicy(user_id=uid, monthly_tokens=16))
            s.add(QuotaPolicy(api_key_id=kid, monthly_tokens=8))
            _, other = add_key(s, uid, [LLM])
        controls.gate = Event()
        with ThreadPoolExecutor(1) as pool:
            attempt = pool.submit(c.post, CHAT, headers=h, json=BODY | {"max_tokens": 26})
            try:
                wait_for(lambda: controls.active == 1)
                report = person.get("me/usage").json()["items"][0]
                assert report["reserved_tokens"] == "30" and report["known_tokens"] is None
                assert report["in_progress"] == 1 and report["request_count"] == 0
            finally:
                controls.gate.set()
            assert attempt.result().status_code == 200
        assert c.post(CHAT, json=BODY, headers=h).status_code == 429
        assert c.post(CHAT, json=BODY, headers=other).status_code == 200
        assert c.post(CHAT, json=BODY, headers=other).status_code == 429
        day = now().astimezone(ZoneInfo("Asia/Shanghai")).date()
        dates = {"from": day.isoformat(), "to": (day + timedelta(days=1)).isoformat()}
        result = person.get("me/usage", params=dates | {"group_by": "day"})
        assert result.status_code == 200
        today = result.json()["items"][0]
        assert today["actual_tokens"] == "16" and today["rejected_count"] == 2
        assert person.get("me/requests", params=dates | {"status": "rejected"}).json()["total"] == 2
        assert (
            person.get("me/usage", params={"from": "2004-01-01", "to": "2004-01-02"}).json()[
                "total"
            ]
            == 0
        )


def test_no_sensitive_fields(inference, caplog):
    c, db, uid, _kid, h = inference
    sentinel = "sensitive-example-7ab22"
    data = BODY | {"messages": [{"role": "user", "content": sentinel}]}
    for mode in ("normal", "5xx"):
        controls.mode = mode
        r = c.post(CHAT, json=data, headers=h)
        assert sentinel not in r.text and h["Authorization"][7:] not in r.text
    with Session(db) as s:
        values = [vars(row) for row in s.scalars(select(Log).where(Log.user_id == uid))]
        values.extend(
            vars(row) for row in s.scalars(select(AuditLog).where(AuditLog.actor_id == uid))
        )
        for value in (sentinel, h["Authorization"][7:]):
            assert value not in repr(values) and value not in caplog.text
