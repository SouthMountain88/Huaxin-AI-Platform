"""Exercise the migrated PostgreSQL schema, including direct writes bypassing the ORM."""

from datetime import UTC, datetime, timedelta, timezone
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import (
    ApiKey,
    ApiRequestLog,
    Base,
    GpuMetric,
    HostMetric,
    Model,
    QuotaPolicy,
    SystemSettings,
    UsageDaily,
    User,
)


def _user(db: Session) -> User:
    user = User(username=uuid4().hex, display_name="Schema test", role="employee")
    db.add(user)
    db.flush()
    return user


def _key_values(user: User) -> dict:
    return {
        "user_id": user.id,
        "name": "Schema test",
        "key_prefix": "test",
        "key_digest": uuid4().bytes + uuid4().bytes,
        "expires_at": datetime.now(UTC) + timedelta(days=1),
    }


def _reject(db: Session, statement, sqlstate: str = "23514") -> None:
    with pytest.raises(IntegrityError) as caught, db.begin_nested():
        db.execute(statement)
    assert caught.value.orig.sqlstate == sqlstate


def test_schema_matches_mappings(db: Session):
    inspector = sa.inspect(db.connection())
    assert len(Base.metadata.tables) == 19
    assert set(inspector.get_table_names()) - {"alembic_version"} == set(Base.metadata.tables)
    for name, table in Base.metadata.tables.items():
        columns = {col["name"]: col for col in inspector.get_columns(name)}
        assert set(columns) == set(table.c.keys())
        assert inspector.get_pk_constraint(name)["constrained_columns"] == list(
            table.primary_key.columns.keys()
        )
        assert {fk["name"] for fk in inspector.get_foreign_keys(name)} == {
            constraint.name for constraint in table.foreign_key_constraints
        }
        assert {
            idx["name"]
            for idx in inspector.get_indexes(name)
            if not idx.get("duplicates_constraint")
        } == {index.name for index in table.indexes}
        for col in table.c:
            assert columns[col.name]["nullable"] == col.nullable, (name, col.name)
            if col.name.endswith("_at"):
                assert columns[col.name]["type"].timezone, (name, col.name)


def test_migration_defaults(db: Session):
    assert {model.model_id: model.gpu_indices for model in db.scalars(sa.select(Model))} == {
        "qwen3.8-27b": [0, 1],
        "qwen3-embedding-4b": [2],
        "qwen3-reranker-0.6b": [2],
    }
    settings = db.scalars(sa.select(SystemSettings)).one()
    assert settings.id == 1
    assert settings.default_key_ttl_days == 180
    assert settings.log_retention_days == 180
    assert settings.gpu_sample_interval_seconds == 5
    assert settings.default_max_concurrency == 2
    assert settings.global_max_concurrency == 30
    update = sa.update(SystemSettings).where(SystemSettings.id == 1)
    _reject(db, update.values(default_key_ttl_days=0))
    _reject(db, update.values(default_key_ttl_days=None), "23502")
    _reject(db, update.values(id=2))


def test_immutable_identity_and_normalized_login(db: Session):
    user = _user(db)
    update = sa.update(User).where(User.id == user.id)
    _reject(db, update.values(account_type="service", role=None))
    _reject(db, update.values(role=None))
    _reject(db, update.values(username="  MIXED  "))
    db.execute(update.values(deleted_at=datetime.now(UTC)))
    _reject(
        db,
        sa.insert(User).values(username=user.username, display_name="Repeat", role="employee"),
        "23505",
    )
    _reject(
        db,
        sa.insert(User).values(
            username=uuid4().hex, account_type="service", role="admin", display_name="Service"
        ),
    )


def test_key_expiration_is_mandatory_and_finite(db: Session):
    values = _key_values(_user(db))
    created = datetime.now(UTC)
    new_key = sa.insert(ApiKey).values(**values, created_at=created)
    _reject(db, new_key.values(expires_at=None), "23502")
    _reject(db, new_key.values(expires_at=created))
    _reject(db, new_key.values(expires_at=created - timedelta(seconds=1)))
    _reject(db, new_key.values(expires_at=sa.literal_column("'infinity'::timestamptz")))


def test_expired_key_cannot_be_reactivated_or_transferred(db: Session):
    user = _user(db)
    other = _user(db)
    now = datetime.now(UTC)
    values = _key_values(user)
    values.update(created_at=now - timedelta(days=2), expires_at=now - timedelta(days=1))
    key = ApiKey(**values)
    db.add(key)
    db.flush()
    update = sa.update(ApiKey).where(ApiKey.id == key.id)
    _reject(db, update.values(expires_at=now + timedelta(days=1)))
    _reject(db, update.values(user_id=other.id))


def test_key_timestamps_in_utc_and_independent_of_default_changes(db: Session):
    user = _user(db)
    local = timezone(timedelta(hours=8))
    created = datetime.now(local)
    expiry = created + timedelta(days=db.get(SystemSettings, 1).default_key_ttl_days)
    values = _key_values(user)
    values.update(created_at=created, expires_at=expiry)
    key = ApiKey(**values)
    db.add(key)
    db.flush()
    db.execute(
        sa.update(SystemSettings).where(SystemSettings.id == 1).values(default_key_ttl_days=30)
    )
    db.refresh(key)
    assert key.expires_at.tzinfo == UTC
    assert key.expires_at == expiry
    assert key.expires_at - key.created_at == timedelta(days=180)


def test_quota_ownership_and_positive_overrides(db: Session):
    user = _user(db)
    key = ApiKey(**_key_values(user))
    db.add(key)
    db.flush()
    insert = sa.insert(QuotaPolicy)
    _reject(db, insert.values(user_id=None, api_key_id=None))
    _reject(db, insert.values(user_id=user.id, api_key_id=key.id))
    _reject(db, insert.values(user_id=user.id, max_input_bytes=-1))
    _reject(db, insert.values(api_key_id=key.id, rpm=0))
    for policy in (insert.values(user_id=user.id), insert.values(api_key_id=key.id)):
        db.execute(policy)
        _reject(db, policy, "23505")


def test_channel_owner_and_unknown_usage(db: Session):
    owner = _user(db)
    other = _user(db)
    key = ApiKey(**_key_values(owner))
    db.add(key)
    db.flush()
    log = sa.insert(ApiRequestLog).values(
        user_id=owner.id,
        api_key_id=key.id,
        channel="api_key",
        model_id="qwen3.8-27b",
        endpoint="/v1/chat/completions",
        settings_version=1,
        user_version=1,
        model_version=1,
        key_version=1,
        status="in_progress",
        reserved_tokens=128,
    )
    _reject(db, log.values(user_id=other.id), "23503")
    _reject(db, log.values(channel="playground"))
    _reject(db, log.values(total_tokens=128, token_source="estimated"))
    request_id = db.scalar(log.returning(ApiRequestLog.request_id))
    settle = (
        sa.update(ApiRequestLog)
        .where(ApiRequestLog.request_id == request_id)
        .values(
            status="disconnected",
            input_tokens=42,
            input_source="actual",
            output_source="unknown",
            token_source="unknown",
        )
    )
    _reject(db, settle)
    _reject(db, settle.values(reserved_tokens=None, total_tokens=0))
    db.execute(settle.values(reserved_tokens=None))
    result = db.get(ApiRequestLog, request_id)
    assert result.input_tokens == 42
    assert result.total_tokens is None
    assert result.reserved_tokens is None


def test_daily_unique_both_with_and_without_key(db: Session):
    user = _user(db)
    key = ApiKey(**_key_values(user))
    db.add(key)
    db.flush()
    now = datetime.now(UTC)
    insert = sa.insert(UsageDaily).values(
        usage_date=now.date(),
        user_id=user.id,
        model_id="qwen3.8-27b",
        channel="playground",
        token_source="unknown",
        last_request_at=now,
        request_count=1,
        success_count=1,
        input_actual_tokens=42,
    )
    _reject(db, insert.values(total_tokens=0))
    _reject(db, insert.values(failed_count=1))
    for daily in (insert, insert.values(channel="api_key", api_key_id=key.id)):
        db.execute(daily)
        _reject(db, daily, "23505")


def test_minute_metrics_missing_values_and_bounds(db: Session):
    minute = datetime.now(UTC).replace(second=0, microsecond=0)
    gpu = sa.insert(GpuMetric).values(
        minute_at=minute, sample_count=12, gpu_index=0, gpu_uuid="test", gpu_name="test"
    )
    _reject(db, gpu.values(minute_at=minute + timedelta(seconds=1)))
    _reject(
        db, gpu.values(utilization_pct_samples=1, utilization_pct_avg=40, utilization_pct_peak=101)
    )
    _reject(db, gpu.values(power_w_samples=0, power_w_avg=0, power_w_peak=0))
    db.execute(gpu)
    assert db.get(GpuMetric, ("test", minute)).power_w_avg is None
    host = sa.insert(HostMetric).values(minute_at=minute, sample_count=12, disk_mount="/data")
    _reject(db, host.values(cpu_pct_samples=13, cpu_pct_avg=20, cpu_pct_peak=50))
    db.execute(host)
