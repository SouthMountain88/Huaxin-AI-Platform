"""Isolated Phase 5 L / F lab. No credentials, destinations or startup switches from normal profiles."""

import json
import os
import time
from types import SimpleNamespace

import httpx
from sqlalchemy import text
from sqlalchemy.engine import URL

from app.core.model_config import load_model_config
from app.core.phase2r import ROUTES
from app.gateway.protocol import Reject, require

from .plan import config, routes

DB = "huaxin_p5_verify"
M2 = os.environ.get("HX_M2_TRIAL") == "1"
SITE = "http://127.0.0.1:18683" if M2 else "http://127.0.0.1:18583"
_active = None


class ModelSpec(SimpleNamespace):
    def model_dump(self, *, include):
        return {k: getattr(self, k) for k in include if hasattr(self, k)}


def directory(files=False, vision=False):
    # Reuse the validated public parameter ranges, never the Mock transport or tokenizer.
    bindings = routes("windows", "direct")
    specs = []
    public = {s.model_type: s for s in load_model_config().models}
    for kind, mid, name, gpus, port, _, path, length in ROUTES:
        s = public[kind]
        base = f"http://127.0.0.1:{port}"
        if bindings[kind] != (mid, base + path) or (
            s.model_id,
            s.display_name,
            s.gpu_indices,
            s.max_context_tokens,
        ) != (mid, name, gpus, length):
            raise RuntimeError("Unreviewed model binding")
        values = {k: getattr(s, k) for k in type(s).model_fields}
        values.update(
            upstream_base_url=base,
            upstream_path=path,
            health_path="/health",
            tokenizer=SimpleNamespace(implementation="phase5_actual_only"),
            max_input_bytes=768 if kind == "llm" else 128,
            max_body_bytes=8192,
            connect_timeout_seconds=3,
            read_timeout_seconds=30,
            total_timeout_seconds=45,
        )
        if kind == "llm":
            if files:
                from app.gateway.extract import LIMIT

                images = LIMIT["m2_image_count"] if M2 else LIMIT["image_count"]
                if not 1 <= images <= 5:
                    raise ValueError("invalid image count")
                values.update(
                    tokenizer=SimpleNamespace(implementation="vllm_tokenize"),
                    native_vision=vision,
                    image_count=images,
                    max_output_tokens=min(s.max_context_tokens, s.max_output_tokens),
                    max_input_bytes=s.max_input_bytes,
                    max_body_bytes=1179648 * images if vision else s.max_body_bytes,
                    max_response_bytes=16 * 1024 * 1024,
                    total_timeout_seconds=90,
                )
            else:
                values["max_output_tokens"] = 256
        else:
            values["max_batch_size"] = 2
        if kind == "reranker":
            values.update(max_top_n=2, default_top_n=2)
        specs.append(ModelSpec(**values))
    return SimpleNamespace(profile="phase5_real", models=tuple(specs))


class TrialLimits:
    def __init__(self, folder, files=False):
        self.files = files
        self.vision = False
        self.left = {"llm": 7, "embedding": 1, "reranker": 1}
        if files:
            self.left.update(embedding=0, reranker=0)
        self.submissions = sum(config()["low"].values())
        self.ends = time.monotonic() + 45 * 60
        self.log = folder / "dispatch.jsonl"
        self.log.touch(exist_ok=False)
        self.paused = False
        self.checking = False

    def submit(self):
        require(not self.paused and time.monotonic() < self.ends, "trial_closed", 403)
        require(self.submissions > 0, "trial_limit", 429)
        self.submissions -= 1

    async def check(self, rt, spec, plan):
        kind = spec.model_type
        require(self.left[kind] > 0, "trial_limit", 429)
        require(not self.checking and not rt.budget.summary()["global"], "concurrency_limit", 429)
        require(
            not plan.meter.mock_counting
            and (
                bool(plan.row.reserved_tokens) if self.files else plan.row.reserved_tokens is None
            ),
            "meter_not_ready",
            503,
        )
        if kind == "llm":
            require(
                (plan.row.channel == "playground" and plan.body["stream"])
                or (self.vision and plan.row.channel == "api_key"),
                "web_trial_only",
                403,
            )
        else:
            require(plan.row.channel == "api_key", "key_required", 403)
        self.checking = True
        try:
            try:
                health = await rt.client.get(spec.upstream_base_url + "/health", timeout=4)
                ok = health.status_code == 200
            except httpx.HTTPError:
                ok = False
            if not ok:
                self.paused = True
                raise Reject(503, "upstream_unavailable")
            require(time.monotonic() < self.ends and not self.paused, "trial_closed", 403)
            self.left[kind] -= 1
            data = {
                "model": spec.model_id,
                "request_id": str(plan.row.request_id),
                "at": time.time(),
                "remaining": self.left.copy(),
            }
            if kind == "llm":
                data.update(
                    {
                        k: plan.body[k]
                        for k in ("temperature", "top_p", "max_tokens", "chat_template_kwargs")
                    }
                )
            with self.log.open("a", encoding="utf8") as log:
                log.write(json.dumps(data) + "\n")
                log.flush()
                os.fsync(log.fileno())
        finally:
            self.checking = False


def verify(engine):
    if engine.url != current().database_url:
        raise RuntimeError("Wrong temporary engine")
    with engine.connect() as c:
        row = c.execute(
            text(
                "SELECT current_database(),current_user,global_max_concurrency,default_max_output_tokens FROM system_settings WHERE id=1"
            )
        ).one()
        if tuple(row) != (DB, DB, 1, current().catalogue.models[0].max_output_tokens):
            raise RuntimeError("Invalid database or unsafe limits")


def activate(password, folder, files=False, vision=False):
    global _active
    if _active is not None or not password or os.environ.get("HX_ENV") != "phase5_real":
        raise RuntimeError("Dedicated L process required")
    _active = SimpleNamespace(
        env="phase5_real",
        frontend_origin=SITE,
        trial_lease_port=18684 if M2 else 18584,
        api_base_url="http://127.0.0.1:18681/v1" if M2 else "http://127.0.0.1:18581/v1",
        database_url=URL.create(
            "postgresql+psycopg",
            username=DB,
            password=password,
            host="127.0.0.1",
            port=15436 if M2 else 15435,
            database=DB,
        ),
        monitor_mode="unavailable",
        mock_estimates=False,
        cookie_secure=False,
        idle_minutes=30,
        session_hours=1,
        login_attempts=8,
        catalogue=directory(files, vision),
        limit=TrialLimits(folder, files),
        verify=verify,
    )
    if vision:
        if not files:
            raise ValueError("vision requires file processing")
        _active.limit.vision = True
        _active.limit.left["llm"] = 30 if M2 else 18
        _active.limit.submissions = 30 if M2 else 18
    return _active


def current():
    if _active is None:
        raise RuntimeError("Phase 5 L not initialized")
    return _active
