import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict, SettingsError
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

BASE = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="HX_", extra="ignore", hide_input_in_errors=True)
    env: Literal["dev", "test"] = "dev"
    database_url: str = Field(repr=False)
    frontend_origin: Literal[
        "http://127.0.0.1:15173", "https://127.0.0.1:15173", "http://127.0.0.1:18283"
    ] = "http://127.0.0.1:15173"
    api_base_url: Literal["http://127.0.0.1:18280/v1"] = "http://127.0.0.1:18280/v1"
    monitor_mode: Literal["mock", "local", "server"] = "local"
    monitor_disk: str | None = None
    mock_estimates: bool = True
    cookie_secure: bool = False
    idle_minutes: int = Field(default=30, ge=1, le=1440)
    session_hours: int = Field(default=168, ge=168, le=168)
    login_attempts: int = Field(default=8, ge=1, le=100)

    @model_validator(mode="after")
    def isolated(self):
        if self.env != "test" and self.frontend_origin.endswith(":18283"):
            raise ValueError("Isolated test origin only")
        if self.monitor_mode == "mock" and self.env != "test":
            raise ValueError("Mock monitoring requires test database")
        url = make_url(self.database_url)
        name = f"huaxin_v11_{self.env}"
        if (
            url.drivername != "postgresql+psycopg"
            or url.database != name
            or url.username != name
            or not url.password
            or url.host != "127.0.0.1"
            or url.port != (17433 if self.env == "test" else 17432)
            or url.query
        ):
            raise ValueError("Only the dedicated local V1.1 PostgreSQL URLs are permitted.")
        if self.frontend_origin.startswith("https:") and not self.cookie_secure:
            raise ValueError("HTTPS requires a secure cookie")
        return self


@lru_cache
def get_settings() -> Settings:
    mode = os.environ.get("HX_ENV", "dev")
    if mode == "phase5_real":
        # Set only by the short-lived, loopback-only L launcher.
        from phase5.workbench import current

        return current()
    if mode not in ("dev", "test"):
        raise RuntimeError("Invalid HX_ENV")
    try:
        settings = Settings(_env_file=BASE / (".env.test" if mode == "test" else ".env"))
    except (ValueError, OSError, SettingsError, ArgumentError):
        raise RuntimeError("Check local Phase 1 settings. See backend/.env.example.") from None
    if settings.env != mode:
        raise RuntimeError("Local environment mismatch")
    return settings
