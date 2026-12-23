"""Create the isolated platform schema and seed its public registry.

Revision ID: 20261217_0001
Revises: None
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "20261217_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "gpu_metrics",
        sa.Column("gpu_uuid", sa.Text(), nullable=False),
        sa.Column("gpu_index", sa.SmallInteger(), nullable=False),
        sa.Column("gpu_name", sa.Text(), nullable=False),
        sa.Column("utilization_pct_avg", sa.Double(), nullable=True),
        sa.Column("utilization_pct_peak", sa.Double(), nullable=True),
        sa.Column("utilization_pct_samples", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("temperature_c_avg", sa.Double(), nullable=True),
        sa.Column("temperature_c_peak", sa.Double(), nullable=True),
        sa.Column("temperature_c_samples", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("power_w_avg", sa.Double(), nullable=True),
        sa.Column("power_w_peak", sa.Double(), nullable=True),
        sa.Column("power_w_samples", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("minute_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sample_count", sa.SmallInteger(), nullable=False),
        sa.Column("memory_total_bytes", sa.BigInteger(), nullable=True),
        sa.Column("memory_used_bytes_avg", sa.Double(), nullable=True),
        sa.Column("memory_used_bytes_peak", sa.Double(), nullable=True),
        sa.Column(
            "memory_used_bytes_samples", sa.SmallInteger(), server_default="0", nullable=False
        ),
        sa.CheckConstraint(
            "(memory_used_bytes_samples = 0 AND memory_used_bytes_avg IS NULL AND memory_used_bytes_peak IS NULL) OR (memory_used_bytes_samples BETWEEN 1 AND sample_count AND memory_used_bytes_avg IS NOT NULL AND memory_used_bytes_peak IS NOT NULL AND memory_used_bytes_avg <= memory_used_bytes_peak AND memory_used_bytes_avg >= 0 AND memory_used_bytes_peak <= 'Infinity'::float8 AND memory_used_bytes_avg > '-Infinity'::float8 AND memory_used_bytes_peak < 'Infinity'::float8)",
            name=op.f("ck_gpu_metrics_memory_used_bytes"),
        ),
        sa.CheckConstraint(
            "(power_w_samples = 0 AND power_w_avg IS NULL AND power_w_peak IS NULL) OR (power_w_samples BETWEEN 1 AND sample_count AND power_w_avg IS NOT NULL AND power_w_peak IS NOT NULL AND power_w_avg <= power_w_peak AND power_w_avg >= 0 AND power_w_peak <= 'Infinity'::float8 AND power_w_avg > '-Infinity'::float8 AND power_w_peak < 'Infinity'::float8)",
            name=op.f("ck_gpu_metrics_power_w"),
        ),
        sa.CheckConstraint(
            "(temperature_c_samples = 0 AND temperature_c_avg IS NULL AND temperature_c_peak IS NULL) OR (temperature_c_samples BETWEEN 1 AND sample_count AND temperature_c_avg IS NOT NULL AND temperature_c_peak IS NOT NULL AND temperature_c_avg <= temperature_c_peak AND temperature_c_avg >= '-Infinity'::float8 AND temperature_c_peak <= 'Infinity'::float8 AND temperature_c_avg > '-Infinity'::float8 AND temperature_c_peak < 'Infinity'::float8)",
            name=op.f("ck_gpu_metrics_temperature_c"),
        ),
        sa.CheckConstraint(
            "(utilization_pct_samples = 0 AND utilization_pct_avg IS NULL AND utilization_pct_peak IS NULL) OR (utilization_pct_samples BETWEEN 1 AND sample_count AND utilization_pct_avg IS NOT NULL AND utilization_pct_peak IS NOT NULL AND utilization_pct_avg <= utilization_pct_peak AND utilization_pct_avg >= 0 AND utilization_pct_peak <= 100 AND utilization_pct_avg > '-Infinity'::float8 AND utilization_pct_peak < 'Infinity'::float8)",
            name=op.f("ck_gpu_metrics_utilization_pct"),
        ),
        sa.CheckConstraint(
            "isfinite(minute_at) AND date_trunc('minute', minute_at) = minute_at AND sample_count > 0 AND memory_total_bytes >= 0",
            name=op.f("ck_gpu_metrics_valid_bucket"),
        ),
        sa.CheckConstraint("gpu_index >= 0", name=op.f("ck_gpu_metrics_gpu_index")),
        sa.PrimaryKeyConstraint("gpu_uuid", "minute_at", name=op.f("pk_gpu_metrics")),
    )
    op.create_index("ix_gpu_minute", "gpu_metrics", ["minute_at"], unique=False)
    op.create_table(
        "host_metrics",
        sa.Column("disk_mount", sa.Text(), nullable=False),
        sa.Column("disk_total_bytes", sa.BigInteger(), nullable=True),
        sa.Column("cpu_pct_avg", sa.Double(), nullable=True),
        sa.Column("cpu_pct_peak", sa.Double(), nullable=True),
        sa.Column("cpu_pct_samples", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("disk_used_bytes_avg", sa.Double(), nullable=True),
        sa.Column("disk_used_bytes_peak", sa.Double(), nullable=True),
        sa.Column("disk_used_bytes_samples", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("minute_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sample_count", sa.SmallInteger(), nullable=False),
        sa.Column("memory_total_bytes", sa.BigInteger(), nullable=True),
        sa.Column("memory_used_bytes_avg", sa.Double(), nullable=True),
        sa.Column("memory_used_bytes_peak", sa.Double(), nullable=True),
        sa.Column(
            "memory_used_bytes_samples", sa.SmallInteger(), server_default="0", nullable=False
        ),
        sa.CheckConstraint(
            "(cpu_pct_samples = 0 AND cpu_pct_avg IS NULL AND cpu_pct_peak IS NULL) OR (cpu_pct_samples BETWEEN 1 AND sample_count AND cpu_pct_avg IS NOT NULL AND cpu_pct_peak IS NOT NULL AND cpu_pct_avg <= cpu_pct_peak AND cpu_pct_avg >= 0 AND cpu_pct_peak <= 100 AND cpu_pct_avg > '-Infinity'::float8 AND cpu_pct_peak < 'Infinity'::float8)",
            name=op.f("ck_host_metrics_cpu_pct"),
        ),
        sa.CheckConstraint(
            "(disk_used_bytes_samples = 0 AND disk_used_bytes_avg IS NULL AND disk_used_bytes_peak IS NULL) OR (disk_used_bytes_samples BETWEEN 1 AND sample_count AND disk_used_bytes_avg IS NOT NULL AND disk_used_bytes_peak IS NOT NULL AND disk_used_bytes_avg <= disk_used_bytes_peak AND disk_used_bytes_avg >= 0 AND disk_used_bytes_peak <= 'Infinity'::float8 AND disk_used_bytes_avg > '-Infinity'::float8 AND disk_used_bytes_peak < 'Infinity'::float8)",
            name=op.f("ck_host_metrics_disk_used_bytes"),
        ),
        sa.CheckConstraint(
            "(memory_used_bytes_samples = 0 AND memory_used_bytes_avg IS NULL AND memory_used_bytes_peak IS NULL) OR (memory_used_bytes_samples BETWEEN 1 AND sample_count AND memory_used_bytes_avg IS NOT NULL AND memory_used_bytes_peak IS NOT NULL AND memory_used_bytes_avg <= memory_used_bytes_peak AND memory_used_bytes_avg >= 0 AND memory_used_bytes_peak <= 'Infinity'::float8 AND memory_used_bytes_avg > '-Infinity'::float8 AND memory_used_bytes_peak < 'Infinity'::float8)",
            name=op.f("ck_host_metrics_memory_used_bytes"),
        ),
        sa.CheckConstraint(
            "isfinite(minute_at) AND date_trunc('minute', minute_at) = minute_at AND sample_count > 0 AND memory_total_bytes >= 0",
            name=op.f("ck_host_metrics_valid_bucket"),
        ),
        sa.CheckConstraint("disk_total_bytes >= 0", name=op.f("ck_host_metrics_disk_size")),
        sa.PrimaryKeyConstraint("minute_at", name=op.f("pk_host_metrics")),
    )
    op.create_table(
        "models",
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("model_type", sa.Text(), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("service_ref", sa.Text(), nullable=False),
        sa.Column("gpu_indices", postgresql.ARRAY(sa.SmallInteger()), nullable=False),
        sa.Column("max_concurrency", sa.Integer(), nullable=True),
        sa.Column("version", sa.BigInteger(), server_default="1", nullable=False),
        sa.CheckConstraint(
            "model_type IN ('llm','embedding','reranker')", name=op.f("ck_models_model_type")
        ),
        sa.CheckConstraint("max_concurrency > 0", name=op.f("ck_models_max_concurrency")),
        sa.CheckConstraint("version > 0", name=op.f("ck_models_version")),
        sa.PrimaryKeyConstraint("model_id", name=op.f("pk_models")),
        sa.UniqueConstraint("service_ref", name=op.f("uq_models_service_ref")),
    )
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=False),
        sa.Column("role", sa.Text(), nullable=True),
        sa.Column("account_type", sa.Text(), server_default="person", nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=True),
        sa.Column(
            "must_change_password", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.BigInteger(), server_default="1", nullable=False),
        sa.CheckConstraint(
            "(account_type = 'person' AND role IS NOT NULL AND role IN ('admin','developer','employee')) OR (account_type = 'service' AND role IS NULL AND password_hash IS NULL AND NOT must_change_password)",
            name=op.f("ck_users_account_type_and_role"),
        ),
        sa.CheckConstraint(
            "username <> '' AND username = lower(btrim(username))",
            name=op.f("ck_users_normalized_username"),
        ),
        sa.CheckConstraint("version > 0", name=op.f("ck_users_version")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("username", name=op.f("uq_users_username")),
    )
    op.create_index("ix_users_account_type_id", "users", ["account_type", "id"], unique=False)
    op.create_table(
        "api_keys",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("key_prefix", sa.Text(), nullable=False),
        sa.Column("key_digest", sa.LargeBinary(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("frozen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.BigInteger(), server_default="1", nullable=False),
        sa.CheckConstraint("btrim(name) <> ''", name=op.f("ck_api_keys_name")),
        sa.CheckConstraint(
            "isfinite(expires_at) AND expires_at > created_at", name=op.f("ck_api_keys_expiry")
        ),
        sa.CheckConstraint("octet_length(key_digest) = 32", name=op.f("ck_api_keys_sha256")),
        sa.CheckConstraint("version > 0", name=op.f("ck_api_keys_version")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_api_keys_user_id"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_api_keys")),
        sa.UniqueConstraint("id", "user_id", name="uq_api_keys_id_user_id"),
        sa.UniqueConstraint("key_digest", name=op.f("uq_api_keys_key_digest")),
    )
    op.create_index(
        "ix_keys_owner_created",
        "api_keys",
        ["user_id", sa.literal_column("created_at DESC"), "id"],
        unique=False,
    )
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("target_type", sa.Text(), nullable=False),
        sa.Column("target_id", sa.Text(), nullable=False),
        sa.Column("result", sa.Text(), nullable=False),
        sa.Column(
            "before_data", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column(
            "after_data", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column("error_type", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["actor_id"], ["users.id"], name=op.f("fk_audit_logs_actor_id"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_logs")),
    )
    op.create_index("ix_audit_actor", "audit_logs", ["actor_id", "created_at"], unique=False)
    op.create_index("ix_audit_created", "audit_logs", ["created_at"], unique=False)
    op.create_index(
        "ix_audit_target", "audit_logs", ["target_type", "target_id", "created_at"], unique=False
    )
    op.create_table(
        "system_settings",
        sa.Column("id", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("default_daily_tokens", sa.BigInteger(), nullable=False),
        sa.Column("default_monthly_tokens", sa.BigInteger(), nullable=False),
        sa.Column("default_max_input_bytes", sa.BigInteger(), nullable=False),
        sa.Column("default_rpm", sa.Integer(), nullable=False),
        sa.Column("default_max_concurrency", sa.Integer(), nullable=False),
        sa.Column("default_max_output_tokens", sa.Integer(), nullable=False),
        sa.Column("global_max_concurrency", sa.Integer(), nullable=False),
        sa.Column("person_max_concurrency", sa.Integer(), nullable=False),
        sa.Column("service_max_concurrency", sa.Integer(), nullable=False),
        sa.Column("default_key_ttl_days", sa.Integer(), server_default="180", nullable=False),
        sa.Column("request_timeout_seconds", sa.Integer(), nullable=False),
        sa.Column("log_retention_days", sa.Integer(), nullable=False),
        sa.Column("gpu_sample_interval_seconds", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("version", sa.BigInteger(), server_default="1", nullable=False),
        sa.CheckConstraint(
            "default_daily_tokens > 0 AND default_monthly_tokens > 0 AND default_max_input_bytes > 0 AND default_rpm > 0 AND default_max_concurrency > 0 AND default_max_output_tokens > 0 AND global_max_concurrency > 0 AND person_max_concurrency > 0 AND service_max_concurrency > 0 AND default_key_ttl_days > 0 AND request_timeout_seconds > 0 AND log_retention_days > 0 AND gpu_sample_interval_seconds > 0",
            name=op.f("ck_system_settings_positive_settings"),
        ),
        sa.CheckConstraint("id = 1", name=op.f("ck_system_settings_singleton")),
        sa.CheckConstraint("version > 0", name=op.f("ck_system_settings_version")),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_system_settings_updated_by"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_system_settings")),
    )
    op.create_table(
        "user_model_permissions",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["model_id"],
            ["models.model_id"],
            name=op.f("fk_user_model_permissions_model_id"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_user_model_permissions_user_id"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("user_id", "model_id", name=op.f("pk_user_model_permissions")),
    )
    op.create_index(
        "ix_user_permissions_model", "user_model_permissions", ["model_id", "user_id"], unique=False
    )
    op.create_table(
        "user_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("token_digest", sa.LargeBinary(), nullable=False),
        sa.Column("csrf_digest", sa.LargeBinary(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "isfinite(expires_at) AND expires_at > created_at", name=op.f("ck_user_sessions_expiry")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_user_sessions_user_id"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_sessions")),
        sa.UniqueConstraint("token_digest", name=op.f("uq_user_sessions_token_digest")),
    )
    op.create_index("ix_sessions_expiry", "user_sessions", ["expires_at"], unique=False)
    op.create_index(
        "ix_sessions_open_user",
        "user_sessions",
        ["user_id"],
        unique=False,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_index(
        "ix_sessions_revoked",
        "user_sessions",
        ["revoked_at"],
        unique=False,
        postgresql_where=sa.text("revoked_at IS NOT NULL"),
    )
    op.create_table(
        "api_key_permissions",
        sa.Column("api_key_id", sa.Uuid(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["api_key_id"],
            ["api_keys.id"],
            name=op.f("fk_api_key_permissions_api_key_id"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["model_id"],
            ["models.model_id"],
            name=op.f("fk_api_key_permissions_model_id"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("api_key_id", "model_id", name=op.f("pk_api_key_permissions")),
    )
    op.create_index(
        "ix_key_permissions_model", "api_key_permissions", ["model_id", "api_key_id"], unique=False
    )
    op.create_table(
        "api_request_logs",
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("api_key_id", sa.Uuid(), nullable=True),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=True),
        sa.Column("model_name", sa.Text(), nullable=True),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("status_code", sa.SmallInteger(), nullable=True),
        sa.Column("error_type", sa.Text(), nullable=True),
        sa.Column("reserved_tokens", sa.BigInteger(), nullable=True),
        sa.Column("latency_ms", sa.BigInteger(), nullable=True),
        sa.Column("ttft_ms", sa.BigInteger(), nullable=True),
        sa.Column("input_tokens", sa.BigInteger(), nullable=True),
        sa.Column("output_tokens", sa.BigInteger(), nullable=True),
        sa.Column("total_tokens", sa.BigInteger(), nullable=True),
        sa.Column("query_tokens", sa.BigInteger(), nullable=True),
        sa.Column("document_tokens", sa.BigInteger(), nullable=True),
        sa.Column("token_source", sa.Text(), nullable=True),
        sa.Column("input_source", sa.Text(), nullable=True),
        sa.Column("output_source", sa.Text(), nullable=True),
        sa.Column("query_source", sa.Text(), nullable=True),
        sa.Column("document_source", sa.Text(), nullable=True),
        sa.Column("vector_count", sa.Integer(), nullable=True),
        sa.Column("scored_document_count", sa.Integer(), nullable=True),
        sa.Column("settings_version", sa.BigInteger(), nullable=False),
        sa.Column("user_version", sa.BigInteger(), nullable=False),
        sa.Column("model_version", sa.BigInteger(), nullable=True),
        sa.Column("key_version", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "((document_source IS NULL OR document_source = 'unknown') AND document_tokens IS NULL) OR (document_source IS NOT NULL AND document_source IN ('actual','estimated') AND document_tokens IS NOT NULL AND document_tokens >= 0)",
            name=op.f("ck_api_request_logs_document_source"),
        ),
        sa.CheckConstraint(
            "((input_source IS NULL OR input_source = 'unknown') AND input_tokens IS NULL) OR (input_source IS NOT NULL AND input_source IN ('actual','estimated') AND input_tokens IS NOT NULL AND input_tokens >= 0)",
            name=op.f("ck_api_request_logs_input_source"),
        ),
        sa.CheckConstraint(
            "((output_source IS NULL OR output_source = 'unknown') AND output_tokens IS NULL) OR (output_source IS NOT NULL AND output_source IN ('actual','estimated') AND output_tokens IS NOT NULL AND output_tokens >= 0)",
            name=op.f("ck_api_request_logs_output_source"),
        ),
        sa.CheckConstraint(
            "((query_source IS NULL OR query_source = 'unknown') AND query_tokens IS NULL) OR (query_source IS NOT NULL AND query_source IN ('actual','estimated') AND query_tokens IS NOT NULL AND query_tokens >= 0)",
            name=op.f("ck_api_request_logs_query_source"),
        ),
        sa.CheckConstraint(
            "((token_source IS NULL OR token_source = 'unknown') AND total_tokens IS NULL) OR (token_source IS NOT NULL AND token_source IN ('actual','estimated') AND total_tokens IS NOT NULL AND total_tokens >= 0)",
            name=op.f("ck_api_request_logs_token_source"),
        ),
        sa.CheckConstraint(
            "(channel = 'api_key' AND api_key_id IS NOT NULL) OR (channel IN ('playground','probe') AND api_key_id IS NULL)",
            name=op.f("ck_api_request_logs_channel"),
        ),
        sa.CheckConstraint(
            "(status IN ('in_progress','rejected') AND token_source IS NULL AND input_source IS NULL AND output_source IS NULL AND query_source IS NULL AND document_source IS NULL) OR (status NOT IN ('in_progress','rejected') AND token_source IS NOT NULL)",
            name=op.f("ck_api_request_logs_settled_usage"),
        ),
        sa.CheckConstraint(
            "reserved_tokens IS NULL OR (status = 'in_progress' AND reserved_tokens >= 0)",
            name=op.f("ck_api_request_logs_reservation"),
        ),
        sa.CheckConstraint(
            "status = 'rejected' OR model_id IS NOT NULL", name=op.f("ck_api_request_logs_model")
        ),
        sa.CheckConstraint(
            "status IN ('in_progress','rejected','succeeded','failed','timeout','disconnected')",
            name=op.f("ck_api_request_logs_status"),
        ),
        sa.CheckConstraint(
            "latency_ms >= 0 AND ttft_ms >= 0 AND ttft_ms <= latency_ms",
            name=op.f("ck_api_request_logs_timing"),
        ),
        sa.CheckConstraint(
            "settings_version > 0 AND user_version > 0 AND model_version > 0 AND key_version > 0",
            name=op.f("ck_api_request_logs_versions"),
        ),
        sa.CheckConstraint(
            "status_code BETWEEN 100 AND 599", name=op.f("ck_api_request_logs_http_status")
        ),
        sa.CheckConstraint(
            "vector_count >= 0 AND scored_document_count >= 0",
            name=op.f("ck_api_request_logs_counts"),
        ),
        sa.ForeignKeyConstraint(
            ["api_key_id", "user_id"],
            ["api_keys.id", "api_keys.user_id"],
            name=op.f("fk_api_request_logs_api_key_id"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["model_id"],
            ["models.model_id"],
            name=op.f("fk_api_request_logs_model_id"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_api_request_logs_user_id"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("request_id", name=op.f("pk_api_request_logs")),
    )
    op.create_index(
        "ix_requests_created",
        "api_request_logs",
        [sa.literal_column("created_at DESC"), sa.literal_column("request_id DESC")],
        unique=False,
    )
    op.create_index(
        "ix_requests_key",
        "api_request_logs",
        ["api_key_id", sa.literal_column("created_at DESC"), sa.literal_column("request_id DESC")],
        unique=False,
        postgresql_where=sa.text("api_key_id IS NOT NULL"),
    )
    op.create_index(
        "ix_requests_model",
        "api_request_logs",
        ["model_id", sa.literal_column("created_at DESC"), sa.literal_column("request_id DESC")],
        unique=False,
    )
    op.create_index(
        "ix_requests_recovery",
        "api_request_logs",
        ["created_at", "request_id"],
        unique=False,
        postgresql_where=sa.text("status = 'in_progress'"),
    )
    op.create_index(
        "ix_requests_reserved",
        "api_request_logs",
        ["user_id", "created_at", "api_key_id"],
        unique=False,
        postgresql_where=sa.text("status = 'in_progress'"),
    )
    op.create_index(
        "ix_requests_user",
        "api_request_logs",
        ["user_id", sa.literal_column("created_at DESC"), sa.literal_column("request_id DESC")],
        unique=False,
    )
    op.create_table(
        "quota_policies",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("api_key_id", sa.Uuid(), nullable=True),
        sa.Column("daily_tokens", sa.BigInteger(), nullable=True),
        sa.Column("monthly_tokens", sa.BigInteger(), nullable=True),
        sa.Column("max_input_bytes", sa.BigInteger(), nullable=True),
        sa.Column("rpm", sa.Integer(), nullable=True),
        sa.Column("max_concurrency", sa.Integer(), nullable=True),
        sa.Column("max_output_tokens", sa.Integer(), nullable=True),
        sa.Column("version", sa.BigInteger(), server_default="1", nullable=False),
        sa.CheckConstraint(
            "daily_tokens > 0 AND monthly_tokens > 0 AND max_input_bytes > 0 AND rpm > 0 AND max_concurrency > 0 AND max_output_tokens > 0",
            name=op.f("ck_quota_policies_positive_overrides"),
        ),
        sa.CheckConstraint(
            "num_nonnulls(user_id, api_key_id) = 1", name=op.f("ck_quota_policies_one_owner")
        ),
        sa.CheckConstraint("version > 0", name=op.f("ck_quota_policies_version")),
        sa.ForeignKeyConstraint(
            ["api_key_id"],
            ["api_keys.id"],
            name=op.f("fk_quota_policies_api_key_id"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_quota_policies_user_id"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quota_policies")),
    )
    op.create_index(
        "uq_quota_key",
        "quota_policies",
        ["api_key_id"],
        unique=True,
        postgresql_where=sa.text("api_key_id IS NOT NULL"),
    )
    op.create_index(
        "uq_quota_user",
        "quota_policies",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("user_id IS NOT NULL"),
    )
    op.create_table(
        "usage_daily",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("usage_date", sa.Date(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("api_key_id", sa.Uuid(), nullable=True),
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("token_source", sa.Text(), nullable=False),
        sa.Column("request_count", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("success_count", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("failed_count", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("timeout_count", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("disconnected_count", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("total_tokens", sa.BigInteger(), nullable=True),
        sa.Column("input_actual_tokens", sa.BigInteger(), nullable=True),
        sa.Column("input_estimated_tokens", sa.BigInteger(), nullable=True),
        sa.Column("input_unknown_count", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("output_actual_tokens", sa.BigInteger(), nullable=True),
        sa.Column("output_estimated_tokens", sa.BigInteger(), nullable=True),
        sa.Column("output_unknown_count", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("query_actual_tokens", sa.BigInteger(), nullable=True),
        sa.Column("query_estimated_tokens", sa.BigInteger(), nullable=True),
        sa.Column("query_unknown_count", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("document_actual_tokens", sa.BigInteger(), nullable=True),
        sa.Column("document_estimated_tokens", sa.BigInteger(), nullable=True),
        sa.Column("document_unknown_count", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("vector_count", sa.BigInteger(), nullable=True),
        sa.Column("scored_document_count", sa.BigInteger(), nullable=True),
        sa.Column("vector_samples", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("scored_document_samples", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("latency_sum_ms", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("latency_samples", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("last_request_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "((token_source IS NULL OR token_source = 'unknown') AND total_tokens IS NULL) OR (token_source IS NOT NULL AND token_source IN ('actual','estimated') AND total_tokens IS NOT NULL AND total_tokens >= 0)",
            name=op.f("ck_usage_daily_token_source"),
        ),
        sa.CheckConstraint(
            "(channel = 'api_key' AND api_key_id IS NOT NULL) OR (channel IN ('playground','probe') AND api_key_id IS NULL)",
            name=op.f("ck_usage_daily_channel"),
        ),
        sa.CheckConstraint(
            "document_actual_tokens >= 0 AND document_estimated_tokens >= 0 AND document_unknown_count BETWEEN 0 AND request_count",
            name=op.f("ck_usage_daily_document"),
        ),
        sa.CheckConstraint(
            "input_actual_tokens >= 0 AND input_estimated_tokens >= 0 AND input_unknown_count BETWEEN 0 AND request_count",
            name=op.f("ck_usage_daily_input"),
        ),
        sa.CheckConstraint(
            "latency_sum_ms >= 0 AND latency_samples BETWEEN 0 AND success_count",
            name=op.f("ck_usage_daily_latency"),
        ),
        sa.CheckConstraint(
            "output_actual_tokens >= 0 AND output_estimated_tokens >= 0 AND output_unknown_count BETWEEN 0 AND request_count",
            name=op.f("ck_usage_daily_output"),
        ),
        sa.CheckConstraint(
            "query_actual_tokens >= 0 AND query_estimated_tokens >= 0 AND query_unknown_count BETWEEN 0 AND request_count",
            name=op.f("ck_usage_daily_query"),
        ),
        sa.CheckConstraint(
            "scored_document_samples BETWEEN 0 AND request_count AND scored_document_count >= 0 AND (scored_document_samples = 0) = (scored_document_count IS NULL)",
            name=op.f("ck_usage_daily_scored_document"),
        ),
        sa.CheckConstraint(
            "success_count >= 0 AND failed_count >= 0 AND timeout_count >= 0 AND disconnected_count >= 0 AND request_count = success_count + failed_count + timeout_count + disconnected_count",
            name=op.f("ck_usage_daily_request_counts"),
        ),
        sa.CheckConstraint(
            "vector_samples BETWEEN 0 AND request_count AND vector_count >= 0 AND (vector_samples = 0) = (vector_count IS NULL)",
            name=op.f("ck_usage_daily_vector"),
        ),
        sa.ForeignKeyConstraint(
            ["api_key_id", "user_id"],
            ["api_keys.id", "api_keys.user_id"],
            name=op.f("fk_usage_daily_api_key_id"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["model_id"],
            ["models.model_id"],
            name=op.f("fk_usage_daily_model_id"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_usage_daily_user_id"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_usage_daily")),
    )
    op.create_index("ix_daily_date", "usage_daily", ["usage_date"], unique=False)
    op.create_index(
        "ix_daily_key",
        "usage_daily",
        ["api_key_id", "usage_date"],
        unique=False,
        postgresql_where=sa.text("api_key_id IS NOT NULL"),
    )
    op.create_index("ix_daily_model", "usage_daily", ["model_id", "usage_date"], unique=False)
    op.create_index(
        "uq_daily_by_key",
        "usage_daily",
        ["user_id", "usage_date", "api_key_id", "model_id", "channel", "token_source"],
        unique=True,
        postgresql_where=sa.text("api_key_id IS NOT NULL"),
    )
    op.create_index(
        "uq_daily_no_key",
        "usage_daily",
        ["user_id", "usage_date", "model_id", "channel", "token_source"],
        unique=True,
        postgresql_where=sa.text("api_key_id IS NULL"),
    )
    _protect_identity()
    _seed_registry()


def _protect_identity() -> None:
    # Immutable ownership keeps historical attribution correct after account changes.
    op.execute("""
        CREATE FUNCTION platform_guard_account_type() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.account_type IS DISTINCT FROM OLD.account_type THEN
                RAISE EXCEPTION 'account type cannot change' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER users_account_type_immutable
        BEFORE UPDATE OF account_type ON users
        FOR EACH ROW EXECUTE FUNCTION platform_guard_account_type()
    """)
    op.execute("""
        CREATE FUNCTION platform_guard_key() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.user_id IS DISTINCT FROM OLD.user_id
               OR NEW.key_digest IS DISTINCT FROM OLD.key_digest
               OR (OLD.disabled_at IS NOT NULL AND NEW.disabled_at IS DISTINCT FROM OLD.disabled_at)
               OR (OLD.deleted_at IS NOT NULL AND NEW.deleted_at IS DISTINCT FROM OLD.deleted_at)
            THEN
                RAISE EXCEPTION 'key ownership, digest or terminal status cannot change'
                    USING ERRCODE = '23514';
            END IF;
            IF NEW.expires_at IS DISTINCT FROM OLD.expires_at AND
               (OLD.expires_at <= clock_timestamp() OR NEW.expires_at <= clock_timestamp()
                OR OLD.frozen_at IS NOT NULL OR OLD.disabled_at IS NOT NULL
                OR OLD.deleted_at IS NOT NULL)
            THEN
                RAISE EXCEPTION 'only an active key can be rescheduled'
                    USING ERRCODE = '23514';
            END IF;
            IF OLD.frozen_at IS NOT NULL AND NEW.frozen_at IS NULL AND
               (OLD.expires_at <= clock_timestamp() OR OLD.disabled_at IS NOT NULL
                OR OLD.deleted_at IS NOT NULL)
            THEN
                RAISE EXCEPTION 'an invalid key cannot be unfrozen' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER api_keys_guard BEFORE UPDATE ON api_keys
        FOR EACH ROW EXECUTE FUNCTION platform_guard_key()
    """)


def _seed_registry() -> None:
    op.execute("""
        INSERT INTO models (model_id, display_name, model_type, endpoint, service_ref, gpu_indices)
        VALUES
            ('qwen3.8-27b', 'Qwen3.8-27B-FP8', 'llm', '/v1/chat/completions',
                'huaxin-ai@llm', ARRAY[0,1]::smallint[]),
            ('qwen3-embedding-4b', 'Qwen3-Embedding-4B', 'embedding', '/v1/embeddings',
                'huaxin-ai@embedding', ARRAY[2]::smallint[]),
            ('qwen3-reranker-0.6b', 'Qwen3-Reranker-0.6B', 'reranker', '/v1/rerank',
                'huaxin-ai@reranker', ARRAY[2]::smallint[])
    """)
    # Development values. Production quotas must be reviewed before deployment.
    op.execute("""
        INSERT INTO system_settings (
            id, default_daily_tokens, default_monthly_tokens, default_max_input_bytes,
            default_rpm, default_max_concurrency, default_max_output_tokens,
            global_max_concurrency, person_max_concurrency, service_max_concurrency,
            default_key_ttl_days, request_timeout_seconds, log_retention_days,
            gpu_sample_interval_seconds
        ) VALUES (1, 100000, 3000000, 1048576, 60, 2, 4096, 30, 30, 10, 180, 120, 180, 5)
    """)


def downgrade() -> None:
    op.drop_table("usage_daily")
    op.drop_table("quota_policies")
    op.drop_table("api_request_logs")
    op.drop_table("api_key_permissions")
    op.drop_table("user_sessions")
    op.drop_table("user_model_permissions")
    op.drop_table("system_settings")
    op.drop_table("audit_logs")
    op.drop_table("api_keys")
    op.drop_table("users")
    op.drop_table("models")
    op.drop_table("host_metrics")
    op.drop_table("gpu_metrics")
    op.execute("DROP FUNCTION platform_guard_key()")
    op.execute("DROP FUNCTION platform_guard_account_type()")
