"""PostgreSQL mappings for the platform. Historical references never cascade."""

from datetime import UTC, date, datetime
from typing import Annotated, Any, ClassVar
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class UTCDateTime(sa.TypeDecorator[datetime]):
    """Use timestamptz and reject implicit conversions from the host time zone."""

    impl = sa.DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None:
            if value.utcoffset() is None:
                raise ValueError("A timezone-aware datetime is required")
            return value.astimezone(UTC)
        return None

    def process_result_value(self, value, dialect):
        return value.astimezone(UTC) if value is not None else None


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict] = {datetime: UTCDateTime(), str: sa.Text()}
    metadata = sa.MetaData(
        naming_convention={
            "pk": "pk_%(table_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
        }
    )


UUIDKey = Annotated[UUID, mapped_column(primary_key=True, default=uuid4)]
Timestamp = Annotated[datetime, mapped_column(server_default=sa.func.now())]
Counter = Annotated[int, mapped_column(sa.BigInteger, server_default="0")]


class Versioned:
    version: Mapped[int] = mapped_column(sa.BigInteger, server_default="1")


class User(Versioned, Base):
    __tablename__ = "users"

    id: Mapped[UUIDKey]
    username: Mapped[str] = mapped_column(sa.String(64), unique=True)
    display_name: Mapped[str] = mapped_column(sa.String(128))
    employee_no: Mapped[str | None] = mapped_column(sa.String(64), unique=True)
    role: Mapped[str | None]
    account_type: Mapped[str] = mapped_column(server_default="person")
    password_hash: Mapped[str | None]
    must_change_password: Mapped[bool] = mapped_column(server_default=sa.false())
    disabled_at: Mapped[datetime | None]
    deleted_at: Mapped[datetime | None]
    created_at: Mapped[Timestamp]
    updated_at: Mapped[Timestamp] = mapped_column(onupdate=sa.func.now())

    __table_args__ = (
        sa.CheckConstraint("version > 0", name="version"),
        sa.CheckConstraint(
            "username <> '' AND username = lower(btrim(username))", name="normalized_username"
        ),
        sa.CheckConstraint(
            "(account_type = 'person' AND role IS NOT NULL "
            "AND role IN ('admin','developer','employee')) OR "
            "(account_type = 'service' AND role IS NULL "
            "AND password_hash IS NULL AND NOT must_change_password)",
            name="account_type_and_role",
        ),
        sa.Index("ix_users_account_type_id", "account_type", "id"),
    )


class Registration(Base):
    __tablename__ = "registration_requests"
    id: Mapped[UUIDKey]
    username: Mapped[str] = mapped_column(sa.String(64))
    display_name: Mapped[str] = mapped_column(sa.String(128))
    employee_no: Mapped[str | None] = mapped_column(sa.String(64))
    password_hash: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default="pending")
    created_at: Mapped[Timestamp]
    decided_at: Mapped[datetime | None]
    reviewer_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="RESTRICT"))
    user_id: Mapped[UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="RESTRICT"), unique=True
    )
    reason: Mapped[str | None]
    __table_args__ = (
        sa.CheckConstraint(
            "username=lower(btrim(username)) AND username<>'' AND btrim(display_name)<>''",
            name="identity",
        ),
        sa.CheckConstraint(
            "(status='pending' AND decided_at IS NULL AND reviewer_id IS NULL AND password_hash IS NOT NULL AND user_id IS NULL AND reason IS NULL) OR (status='approved' AND decided_at IS NOT NULL AND reviewer_id IS NOT NULL AND password_hash IS NULL AND user_id IS NOT NULL AND reason IS NULL) OR (status='rejected' AND decided_at IS NOT NULL AND reviewer_id IS NOT NULL AND user_id IS NULL AND reason IS NOT NULL AND btrim(reason)<>'')",
            name="decision",
        ),
        sa.Index(
            "uq_registration_active_name",
            "username",
            unique=True,
            postgresql_where=sa.text("password_hash IS NOT NULL"),
        ),
        sa.Index(
            "uq_registration_pending_no",
            "employee_no",
            unique=True,
            postgresql_where=sa.text("status='pending'"),
        ),
        sa.Index("ix_registration_status_time", "status", "created_at"),
    )


class UserSession(Base):
    __tablename__ = "user_sessions"

    id: Mapped[UUIDKey]
    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="RESTRICT"))
    token_digest: Mapped[bytes] = mapped_column(unique=True)
    csrf_digest: Mapped[bytes]
    created_at: Mapped[Timestamp]
    last_seen_at: Mapped[Timestamp]
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None] = mapped_column()

    __table_args__ = (
        sa.CheckConstraint("isfinite(expires_at) AND expires_at > created_at", name="expiry"),
        sa.Index("ix_sessions_open_user", "user_id", postgresql_where=revoked_at.is_(None)),
        sa.Index("ix_sessions_expiry", "expires_at"),
        sa.Index("ix_sessions_revoked", "revoked_at", postgresql_where=revoked_at.is_not(None)),
    )


class ApiKey(Versioned, Base):
    __tablename__ = "api_keys"

    id: Mapped[UUIDKey]
    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(sa.String(128))
    key_prefix: Mapped[str]
    key_digest: Mapped[bytes] = mapped_column(unique=True)
    created_at: Mapped[Timestamp]
    expires_at: Mapped[datetime]
    last_used_at: Mapped[datetime | None]
    frozen_at: Mapped[datetime | None]
    disabled_at: Mapped[datetime | None]
    deleted_at: Mapped[datetime | None]

    __table_args__ = (
        sa.UniqueConstraint("id", "user_id", name="uq_api_keys_id_user_id"),
        sa.CheckConstraint("version > 0", name="version"),
        sa.CheckConstraint("btrim(name) <> ''", name="name"),
        sa.CheckConstraint("octet_length(key_digest) = 32", name="sha256"),
        sa.CheckConstraint("isfinite(expires_at) AND expires_at > created_at", name="expiry"),
        sa.Index("ix_keys_owner_created", "user_id", sa.text("created_at DESC"), "id"),
    )


class Model(Versioned, Base):
    __tablename__ = "models"

    model_id: Mapped[str] = mapped_column(primary_key=True)
    display_name: Mapped[str]
    model_type: Mapped[str]
    endpoint: Mapped[str]
    service_ref: Mapped[str] = mapped_column(unique=True)
    gpu_indices: Mapped[list[int]] = mapped_column(ARRAY(sa.SmallInteger))
    max_concurrency: Mapped[int | None]

    __table_args__ = (
        sa.CheckConstraint("model_type IN ('llm','embedding','reranker')", name="model_type"),
        sa.CheckConstraint("version > 0", name="version"),
        sa.CheckConstraint("max_concurrency > 0", name="max_concurrency"),
    )


class UserModelPermission(Base):
    __tablename__ = "user_model_permissions"

    user_id: Mapped[UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True
    )
    model_id: Mapped[str] = mapped_column(
        sa.ForeignKey("models.model_id", ondelete="RESTRICT"), primary_key=True
    )
    __table_args__ = (sa.Index("ix_user_permissions_model", "model_id", "user_id"),)


class ApiKeyPermission(Base):
    __tablename__ = "api_key_permissions"

    api_key_id: Mapped[UUID] = mapped_column(
        sa.ForeignKey("api_keys.id", ondelete="RESTRICT"), primary_key=True
    )
    model_id: Mapped[str] = mapped_column(
        sa.ForeignKey("models.model_id", ondelete="RESTRICT"), primary_key=True
    )
    __table_args__ = (sa.Index("ix_key_permissions_model", "model_id", "api_key_id"),)


class QuotaPolicy(Versioned, Base):
    __tablename__ = "quota_policies"

    id: Mapped[UUIDKey]
    user_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="RESTRICT"))
    api_key_id: Mapped[UUID | None] = mapped_column(
        sa.ForeignKey("api_keys.id", ondelete="RESTRICT")
    )
    daily_tokens: Mapped[int | None] = mapped_column(sa.BigInteger)
    monthly_tokens: Mapped[int | None] = mapped_column(sa.BigInteger)
    max_input_bytes: Mapped[int | None] = mapped_column(sa.BigInteger)
    rpm: Mapped[int | None]
    max_concurrency: Mapped[int | None]
    max_output_tokens: Mapped[int | None]

    __table_args__ = (
        sa.CheckConstraint("num_nonnulls(user_id, api_key_id) = 1", name="one_owner"),
        sa.CheckConstraint("version > 0", name="version"),
        sa.CheckConstraint(
            "daily_tokens > 0 AND monthly_tokens > 0 AND max_input_bytes > 0 "
            "AND rpm > 0 AND max_concurrency > 0 AND max_output_tokens > 0",
            name="positive_overrides",
        ),
        sa.Index("uq_quota_user", "user_id", unique=True, postgresql_where=user_id.is_not(None)),
        sa.Index(
            "uq_quota_key", "api_key_id", unique=True, postgresql_where=api_key_id.is_not(None)
        ),
    )


def _attribution_constraints():
    return (
        sa.ForeignKeyConstraint(
            ["api_key_id", "user_id"], ["api_keys.id", "api_keys.user_id"], ondelete="RESTRICT"
        ),
        sa.CheckConstraint(
            "(channel = 'api_key' AND api_key_id IS NOT NULL) OR "
            "(channel IN ('playground','probe') AND api_key_id IS NULL)",
            name="channel",
        ),
    )


def _token_pair(source: str, tokens: str):
    # PostgreSQL CHECK accepts NULL. Explicitly guard both sides of each pair.
    return sa.CheckConstraint(
        f"(({source} IS NULL OR {source} = 'unknown') AND {tokens} IS NULL) OR "
        f"({source} IS NOT NULL AND {source} IN ('actual','estimated') "
        f"AND {tokens} IS NOT NULL AND {tokens} >= 0)",
        name=source,
    )


def _request_index(name: str, *columns: str, where: str | None = None):
    return sa.Index(
        name,
        *columns,
        sa.text("created_at DESC"),
        sa.text("request_id DESC"),
        postgresql_where=sa.text(where) if where else None,
    )


class ApiRequestLog(Base):
    __tablename__ = "api_request_logs"

    request_id: Mapped[UUIDKey]
    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="RESTRICT"))
    api_key_id: Mapped[UUID | None]
    channel: Mapped[str]
    model_id: Mapped[str | None] = mapped_column(
        sa.ForeignKey("models.model_id", ondelete="RESTRICT")
    )
    model_name: Mapped[str | None]
    endpoint: Mapped[str]
    created_at: Mapped[Timestamp]
    finished_at: Mapped[datetime | None]
    status: Mapped[str]
    status_code: Mapped[int | None] = mapped_column(sa.SmallInteger)
    error_type: Mapped[str | None]
    reserved_tokens: Mapped[int | None] = mapped_column(sa.BigInteger)
    latency_ms: Mapped[int | None] = mapped_column(sa.BigInteger)
    ttft_ms: Mapped[int | None] = mapped_column(sa.BigInteger)
    input_tokens: Mapped[int | None] = mapped_column(sa.BigInteger)
    output_tokens: Mapped[int | None] = mapped_column(sa.BigInteger)
    total_tokens: Mapped[int | None] = mapped_column(sa.BigInteger)
    query_tokens: Mapped[int | None] = mapped_column(sa.BigInteger)
    document_tokens: Mapped[int | None] = mapped_column(sa.BigInteger)
    token_source: Mapped[str | None]
    input_source: Mapped[str | None]
    output_source: Mapped[str | None]
    query_source: Mapped[str | None]
    document_source: Mapped[str | None]
    vector_count: Mapped[int | None]
    scored_document_count: Mapped[int | None]
    settings_version: Mapped[int] = mapped_column(sa.BigInteger)
    user_version: Mapped[int] = mapped_column(sa.BigInteger)
    model_version: Mapped[int | None] = mapped_column(sa.BigInteger)
    key_version: Mapped[int | None] = mapped_column(sa.BigInteger)

    __table_args__ = (
        *_attribution_constraints(),
        sa.CheckConstraint(
            "status IN ('in_progress','rejected','succeeded','failed','timeout','disconnected')",
            name="status",
        ),
        sa.CheckConstraint("status = 'rejected' OR model_id IS NOT NULL", name="model"),
        sa.CheckConstraint("status_code BETWEEN 100 AND 599", name="http_status"),
        sa.CheckConstraint(
            "settings_version > 0 AND user_version > 0 AND model_version > 0 AND key_version > 0",
            name="versions",
        ),
        sa.CheckConstraint(
            "reserved_tokens IS NULL OR (status = 'in_progress' AND reserved_tokens >= 0)",
            name="reservation",
        ),
        sa.CheckConstraint(
            "latency_ms >= 0 AND ttft_ms >= 0 AND ttft_ms <= latency_ms", name="timing"
        ),
        sa.CheckConstraint("vector_count >= 0 AND scored_document_count >= 0", name="counts"),
        sa.CheckConstraint(
            "(status IN ('in_progress','rejected') AND token_source IS NULL "
            "AND input_source IS NULL AND output_source IS NULL AND query_source IS NULL "
            "AND document_source IS NULL) OR "
            "(status NOT IN ('in_progress','rejected') AND token_source IS NOT NULL)",
            name="settled_usage",
        ),
        _token_pair("token_source", "total_tokens"),
        _token_pair("input_source", "input_tokens"),
        _token_pair("output_source", "output_tokens"),
        _token_pair("query_source", "query_tokens"),
        _token_pair("document_source", "document_tokens"),
        _request_index("ix_requests_created"),
        _request_index("ix_requests_user", "user_id"),
        _request_index("ix_requests_model", "model_id"),
        _request_index("ix_requests_key", "api_key_id", where="api_key_id IS NOT NULL"),
        sa.Index(
            "ix_requests_reserved",
            "user_id",
            "created_at",
            "api_key_id",
            postgresql_where=sa.text("status = 'in_progress'"),
        ),
        sa.Index(
            "ix_requests_recovery",
            "created_at",
            "request_id",
            postgresql_where=sa.text("status = 'in_progress'"),
        ),
    )


class UsageDaily(Base):
    __tablename__ = "usage_daily"

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(), primary_key=True)
    usage_date: Mapped[date]
    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="RESTRICT"))
    api_key_id: Mapped[UUID | None]
    model_id: Mapped[str] = mapped_column(sa.ForeignKey("models.model_id", ondelete="RESTRICT"))
    channel: Mapped[str]
    token_source: Mapped[str]
    request_count: Mapped[Counter]
    success_count: Mapped[Counter]
    failed_count: Mapped[Counter]
    timeout_count: Mapped[Counter]
    disconnected_count: Mapped[Counter]
    total_tokens: Mapped[int | None] = mapped_column(sa.BigInteger)
    input_actual_tokens: Mapped[int | None] = mapped_column(sa.BigInteger)
    input_estimated_tokens: Mapped[int | None] = mapped_column(sa.BigInteger)
    input_unknown_count: Mapped[Counter]
    output_actual_tokens: Mapped[int | None] = mapped_column(sa.BigInteger)
    output_estimated_tokens: Mapped[int | None] = mapped_column(sa.BigInteger)
    output_unknown_count: Mapped[Counter]
    query_actual_tokens: Mapped[int | None] = mapped_column(sa.BigInteger)
    query_estimated_tokens: Mapped[int | None] = mapped_column(sa.BigInteger)
    query_unknown_count: Mapped[Counter]
    document_actual_tokens: Mapped[int | None] = mapped_column(sa.BigInteger)
    document_estimated_tokens: Mapped[int | None] = mapped_column(sa.BigInteger)
    document_unknown_count: Mapped[Counter]
    vector_count: Mapped[int | None] = mapped_column(sa.BigInteger)
    scored_document_count: Mapped[int | None] = mapped_column(sa.BigInteger)
    vector_samples: Mapped[Counter]
    scored_document_samples: Mapped[Counter]
    latency_sum_ms: Mapped[Counter]
    latency_samples: Mapped[Counter]
    last_request_at: Mapped[datetime]

    __table_args__ = (
        *_attribution_constraints(),
        _token_pair("token_source", "total_tokens"),
        sa.CheckConstraint(
            "success_count >= 0 AND failed_count >= 0 AND timeout_count >= 0 "
            "AND disconnected_count >= 0 AND request_count = "
            "success_count + failed_count + timeout_count + disconnected_count",
            name="request_counts",
        ),
        sa.CheckConstraint(
            "latency_sum_ms >= 0 AND latency_samples BETWEEN 0 AND success_count",
            name="latency",
        ),
        *(
            sa.CheckConstraint(
                f"{part}_actual_tokens >= 0 AND {part}_estimated_tokens >= 0 "
                f"AND {part}_unknown_count BETWEEN 0 AND request_count",
                name=part,
            )
            for part in ("input", "output", "query", "document")
        ),
        *(
            sa.CheckConstraint(
                f"{part}_samples BETWEEN 0 AND request_count AND {part}_count >= 0 "
                f"AND ({part}_samples = 0) = ({part}_count IS NULL)",
                name=part,
            )
            for part in ("vector", "scored_document")
        ),
        sa.Index(
            "uq_daily_by_key",
            "user_id",
            "usage_date",
            "api_key_id",
            "model_id",
            "channel",
            "token_source",
            unique=True,
            postgresql_where=sa.text("api_key_id IS NOT NULL"),
        ),
        sa.Index(
            "uq_daily_no_key",
            "user_id",
            "usage_date",
            "model_id",
            "channel",
            "token_source",
            unique=True,
            postgresql_where=sa.text("api_key_id IS NULL"),
        ),
        sa.Index(
            "ix_daily_key",
            "api_key_id",
            "usage_date",
            postgresql_where=sa.text("api_key_id IS NOT NULL"),
        ),
        sa.Index("ix_daily_model", "model_id", "usage_date"),
        sa.Index("ix_daily_date", "usage_date"),
    )


class SystemSettings(Versioned, Base):
    __tablename__ = "system_settings"

    id: Mapped[int] = mapped_column(sa.SmallInteger, primary_key=True, autoincrement=False)
    default_daily_tokens: Mapped[int] = mapped_column(sa.BigInteger)
    default_monthly_tokens: Mapped[int] = mapped_column(sa.BigInteger)
    default_max_input_bytes: Mapped[int] = mapped_column(sa.BigInteger)
    default_rpm: Mapped[int]
    default_max_concurrency: Mapped[int]
    default_max_output_tokens: Mapped[int]
    global_max_concurrency: Mapped[int]
    person_max_concurrency: Mapped[int]
    service_max_concurrency: Mapped[int]
    default_key_ttl_days: Mapped[int] = mapped_column(server_default="180")
    request_timeout_seconds: Mapped[int]
    log_retention_days: Mapped[int]
    gpu_sample_interval_seconds: Mapped[int]
    updated_at: Mapped[Timestamp] = mapped_column(onupdate=sa.func.now())
    updated_by: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="RESTRICT"))

    __table_args__ = (
        sa.CheckConstraint("id = 1", name="singleton"),
        sa.CheckConstraint("version > 0", name="version"),
        sa.CheckConstraint(
            "default_daily_tokens > 0 AND default_monthly_tokens > 0 AND default_max_input_bytes > 0 "
            "AND default_rpm > 0 AND default_max_concurrency > 0 AND default_max_output_tokens > 0 "
            "AND global_max_concurrency > 0 AND person_max_concurrency > 0 "
            "AND service_max_concurrency > 0 AND default_key_ttl_days > 0 "
            "AND request_timeout_seconds > 0 AND log_retention_days > 0 "
            "AND gpu_sample_interval_seconds > 0",
            name="positive_settings",
        ),
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(), primary_key=True)
    created_at: Mapped[Timestamp]
    actor_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="RESTRICT"))
    request_id: Mapped[UUID] = mapped_column(default=uuid4)
    action: Mapped[str]
    target_type: Mapped[str]
    target_id: Mapped[str]
    result: Mapped[str]
    before_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    after_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    error_type: Mapped[str | None]

    __table_args__ = (
        sa.Index("ix_audit_created", "created_at"),
        sa.Index("ix_audit_actor", "actor_id", "created_at"),
        sa.Index("ix_audit_target", "target_type", "target_id", "created_at"),
    )


class MinuteBucket:
    minute_at: Mapped[datetime] = mapped_column(primary_key=True)
    sample_count: Mapped[int] = mapped_column(sa.SmallInteger)
    memory_total_bytes: Mapped[int | None] = mapped_column(sa.BigInteger)
    memory_used_bytes_avg: Mapped[float | None] = mapped_column(sa.Double)
    memory_used_bytes_peak: Mapped[float | None] = mapped_column(sa.Double)
    memory_used_bytes_samples: Mapped[int] = mapped_column(sa.SmallInteger, server_default="0")


def _metric_checks(*metrics: str):
    yield sa.CheckConstraint(
        "isfinite(minute_at) AND date_trunc('minute', minute_at) = minute_at "
        "AND sample_count > 0 AND memory_total_bytes >= 0",
        name="valid_bucket",
    )
    for metric in ("memory_used_bytes", *metrics):
        avg, peak, samples = f"{metric}_avg", f"{metric}_peak", f"{metric}_samples"
        limit = 100 if metric.endswith("_pct") else "'Infinity'::float8"
        lower = "'-Infinity'::float8" if metric == "temperature_c" else 0
        yield sa.CheckConstraint(
            f"({samples} = 0 AND {avg} IS NULL AND {peak} IS NULL) OR "
            f"({samples} BETWEEN 1 AND sample_count AND {avg} IS NOT NULL AND {peak} IS NOT NULL "
            f"AND {avg} <= {peak} AND {avg} >= {lower} AND {peak} <= {limit} "
            f"AND {avg} > '-Infinity'::float8 AND {peak} < 'Infinity'::float8)",
            name=metric,
        )


class GpuMetric(MinuteBucket, Base):
    __tablename__ = "gpu_metrics"

    gpu_uuid: Mapped[str] = mapped_column(primary_key=True)
    gpu_index: Mapped[int] = mapped_column(sa.SmallInteger)
    gpu_name: Mapped[str]
    utilization_pct_avg: Mapped[float | None] = mapped_column(sa.Double)
    utilization_pct_peak: Mapped[float | None] = mapped_column(sa.Double)
    utilization_pct_samples: Mapped[int] = mapped_column(sa.SmallInteger, server_default="0")
    temperature_c_avg: Mapped[float | None] = mapped_column(sa.Double)
    temperature_c_peak: Mapped[float | None] = mapped_column(sa.Double)
    temperature_c_samples: Mapped[int] = mapped_column(sa.SmallInteger, server_default="0")
    power_w_avg: Mapped[float | None] = mapped_column(sa.Double)
    power_w_peak: Mapped[float | None] = mapped_column(sa.Double)
    power_w_samples: Mapped[int] = mapped_column(sa.SmallInteger, server_default="0")

    __table_args__ = (
        *_metric_checks("utilization_pct", "temperature_c", "power_w"),
        sa.CheckConstraint("gpu_index >= 0", name="gpu_index"),
        sa.Index("ix_gpu_minute", "minute_at"),
    )


class HostMetric(MinuteBucket, Base):
    __tablename__ = "host_metrics"

    disk_mount: Mapped[str]
    disk_total_bytes: Mapped[int | None] = mapped_column(sa.BigInteger)
    cpu_pct_avg: Mapped[float | None] = mapped_column(sa.Double)
    cpu_pct_peak: Mapped[float | None] = mapped_column(sa.Double)
    cpu_pct_samples: Mapped[int] = mapped_column(sa.SmallInteger, server_default="0")
    disk_used_bytes_avg: Mapped[float | None] = mapped_column(sa.Double)
    disk_used_bytes_peak: Mapped[float | None] = mapped_column(sa.Double)
    disk_used_bytes_samples: Mapped[int] = mapped_column(sa.SmallInteger, server_default="0")

    __table_args__ = (
        *_metric_checks("cpu_pct", "disk_used_bytes"),
        sa.CheckConstraint("disk_total_bytes >= 0", name="disk_size"),
    )


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[UUIDKey]
    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(sa.String(96))
    created_at: Mapped[Timestamp]
    updated_at: Mapped[Timestamp]
    __table_args__ = (sa.Index("ix_conversation_recent", "user_id", "updated_at", "id"),)


class ConversationMessage(Base):
    __tablename__ = "conversation_messages"
    id: Mapped[UUIDKey]
    conversation_id: Mapped[UUID] = mapped_column(
        sa.ForeignKey("conversations.id", ondelete="CASCADE")
    )
    position: Mapped[int]
    submission_id: Mapped[UUID]
    request_id: Mapped[UUID]
    role: Mapped[str] = mapped_column(sa.String(12))
    body: Mapped[str]
    status: Mapped[str] = mapped_column(sa.String(16))
    details: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[Timestamp]
    __table_args__ = (
        sa.UniqueConstraint("conversation_id", "position", name="uq_conversation_position"),
        sa.UniqueConstraint("submission_id", "role", name="uq_submission_role"),
        sa.CheckConstraint(
            "role IN ('user','assistant') AND position > 0", name="valid_role_position"
        ),
        sa.CheckConstraint(
            "status IN ('sent','generating','completed','stopped','incomplete')",
            name="valid_status",
        ),
        sa.Index("ix_message_request", "request_id"),
    )


class ConversationAttachment(Base):
    __tablename__ = "conversation_attachments"
    id: Mapped[UUIDKey]
    conversation_id: Mapped[UUID] = mapped_column(
        sa.ForeignKey("conversations.id", ondelete="CASCADE")
    )
    message_id: Mapped[UUID] = mapped_column(
        sa.ForeignKey("conversation_messages.id", ondelete="CASCADE")
    )
    name: Mapped[str]
    size: Mapped[int]
    stored_bytes: Mapped[int]
    checksum: Mapped[str] = mapped_column(sa.String(64))
    created_at: Mapped[Timestamp]
    __table_args__ = (
        sa.Index("ix_conversation_attachments_conversation_id", "conversation_id"),
        sa.CheckConstraint("size > 0 AND stored_bytes > 0", name="valid_sizes"),
    )


class OfficeJob(Base):
    """Owner is always determined through the conversation, never from a request field."""

    __tablename__ = "office_jobs"
    id: Mapped[UUIDKey]
    conversation_id: Mapped[UUID] = mapped_column(
        sa.ForeignKey("conversations.id", ondelete="CASCADE")
    )
    message_id: Mapped[UUID | None] = mapped_column(
        sa.ForeignKey("conversation_messages.id", ondelete="CASCADE")
    )
    submission_id: Mapped[UUID]
    session_id: Mapped[UUID]
    tool: Mapped[str]
    params: Mapped[dict] = mapped_column(JSONB)
    request_ids: Mapped[list[UUID]] = mapped_column(ARRAY(sa.Uuid), server_default="{}")
    status: Mapped[str]
    progress: Mapped[int] = mapped_column(server_default="0")
    error: Mapped[str | None]
    created_at: Mapped[Timestamp]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    cancelled_at: Mapped[datetime | None]

    __table_args__ = (
        sa.UniqueConstraint("conversation_id", "submission_id"),
        sa.Index("ix_office_queue", "status", "created_at"),
        sa.CheckConstraint(
            "status in ('queued','running','succeeded','failed','cancelled')", name="status"
        ),
        sa.CheckConstraint(
            "progress between 0 and 100 and (status='succeeded')=(progress=100)", name="progress"
        ),
        sa.CheckConstraint(
            "(status in ('queued','running'))=(finished_at is null) and (status='cancelled')=(cancelled_at is not null) and (status='failed')=(error is not null)",
            name="terminal",
        ),
    )


class OfficeFile(Base):
    __tablename__ = "office_files"
    id: Mapped[UUIDKey]
    job_id: Mapped[UUID] = mapped_column(sa.ForeignKey("office_jobs.id", ondelete="CASCADE"))
    kind: Mapped[str]
    slot: Mapped[int] = mapped_column(sa.SmallInteger, server_default="0")
    series_id: Mapped[UUID]
    parent_id: Mapped[UUID | None] = mapped_column(
        sa.ForeignKey("office_files.id", ondelete="CASCADE")
    )
    version: Mapped[int]
    name: Mapped[str]
    stored_bytes: Mapped[int] = mapped_column(sa.BigInteger)
    checksum: Mapped[str] = mapped_column(sa.String(64))
    created_at: Mapped[Timestamp]
    expires_at: Mapped[datetime | None]
    __table_args__ = (
        sa.UniqueConstraint("job_id", "kind", "slot"),
        sa.CheckConstraint("slot=0 or (slot between 1 and 3 and kind='result')", name="slot"),
        sa.UniqueConstraint("series_id", "version"),
        sa.Index("ix_office_expires", "expires_at"),
        sa.CheckConstraint(
            "kind in ('original','result') and (kind!='original' or version=1)", name="kind"
        ),
        sa.CheckConstraint("version>=1 and (version=1)=(parent_id is null)", name="version"),
        sa.CheckConstraint("stored_bytes>0 and checksum ~ '^[0-9a-f]{64}$'", name="payload"),
    )
