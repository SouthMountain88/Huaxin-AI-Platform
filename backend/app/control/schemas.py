from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)

Role = Literal["admin", "developer", "employee"]
Username = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.@-]+$"
    ),
]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
Password = Annotated[SecretStr, Field(min_length=12, max_length=128)]
Positive = Annotated[int, Field(gt=0, le=10**12, strict=True)]
Small = Annotated[int, Field(gt=0, le=1000000, strict=True)]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Login(Body):
    username: str = Field(min_length=1, max_length=64)
    password: SecretStr = Field(min_length=1, max_length=128)


class ChangePassword(Body):
    old_password: SecretStr = Field(min_length=1, max_length=128)
    new_password: Password


class ResetPassword(Body):
    temporary_password: Password


class Quota(Body):
    daily_tokens: Positive | None = None
    monthly_tokens: Positive | None = None
    rpm: Small | None = None
    max_concurrency: Small | None = None
    max_input_bytes: Positive | None = None
    max_output_tokens: Small | None = None


class UserPatch(Body):
    display_name: DisplayName | None = None
    role: Role | None = None
    model_ids: list[str] | None = Field(default=None, max_length=3)
    quota: Quota | None = None

    @model_validator(mode="after")
    def fields(self):
        if not self.model_fields_set or any(
            getattr(self, k) is None for k in self.model_fields_set
        ):
            raise ValueError("empty patch or null field")
        return self

    @field_validator("model_ids")
    @classmethod
    def unique(cls, ids):
        if ids is not None and len(ids) != len(set(ids)):
            raise ValueError("duplicate model")
        return ids


class UserCreate(UserPatch):
    username: Username
    account_type: Literal["person"] = "person"
    display_name: DisplayName
    role: Role
    temporary_password: Password | None = None


class SettingsPatch(Body):
    default_daily_tokens: Positive | None = None
    default_monthly_tokens: Positive | None = None
    default_rpm: Small | None = None
    default_max_concurrency: Small | None = None
    default_max_input_bytes: Positive | None = None
    default_max_output_tokens: Small | None = None
    global_max_concurrency: Small | None = None
    person_max_concurrency: Small | None = None
    service_max_concurrency: Small | None = None
    default_key_ttl_days: int | None = Field(default=None, gt=0, le=3650, strict=True)
    request_timeout_seconds: int | None = Field(default=None, gt=0, le=3600, strict=True)
    log_retention_days: int | None = Field(default=None, gt=0, le=3650, strict=True)
    gpu_sample_interval_seconds: int | None = Field(default=None, gt=0, le=60, strict=True)

    @model_validator(mode="after")
    def fields(self):
        if not self.model_fields_set or any(
            getattr(self, k) is None for k in self.model_fields_set
        ):
            raise ValueError("empty patch or null field")
        return self
