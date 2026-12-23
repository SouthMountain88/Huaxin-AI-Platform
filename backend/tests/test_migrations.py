"""Verify the whole migration chain inside a disposable PostgreSQL schema."""

import os
from pathlib import Path
from uuid import uuid4

import sqlalchemy as sa
from alembic.config import Config

from alembic import command
from app.core.config import get_settings
from app.db.models import Base
from app.db.session import get_engine


def _assert_head(connection: sa.Connection, schema: str) -> None:
    assert connection.scalar(sa.text("SELECT current_schema()")) == schema
    assert set(sa.inspect(connection).get_table_names(schema=schema)) == {
        "alembic_version",
        *Base.metadata.tables,
    }
    assert connection.scalar(sa.text("SELECT version_num FROM alembic_version")) == "20261221_0006"
    assert connection.scalar(sa.text("SELECT count(*) FROM models")) == 3
    assert connection.scalar(sa.text("SELECT count(*) FROM users")) == 0
    assert connection.scalar(sa.text("SELECT count(*) FROM api_keys")) == 0
    defaults = connection.execute(
        sa.text(
            "SELECT id, default_key_ttl_days, default_max_concurrency, global_max_concurrency, "
            "gpu_sample_interval_seconds, log_retention_days, updated_at FROM system_settings"
        )
    ).one()
    assert defaults[:6] == (1, 180, 2, 30, 5, 180)
    assert defaults.updated_at.utcoffset().total_seconds() == 0


def test_migration_round_trip():
    if os.environ.get("HX_ENV") != "test" or get_settings().env != "test":
        raise RuntimeError("The migration test requires HX_ENV=test")

    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    schema = f"migration_{uuid4().hex}"
    with get_engine().connect() as connection:
        transaction = connection.begin()
        try:
            identity = connection.execute(
                sa.text("SELECT current_database(), current_user, current_setting('TimeZone')")
            ).one()
            if tuple(identity) != ("huaxin_v11_test", "huaxin_v11_test", "UTC"):
                raise RuntimeError(
                    "The database, role or timezone is not the dedicated test target"
                )

            # CREATE without IF NOT EXISTS ensures a collision cannot reuse any existing schema.
            connection.execute(sa.schema.CreateSchema(schema))
            connection.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
            if connection.scalar(sa.text("SELECT current_schemas(false)")) != [schema]:
                raise RuntimeError("Failed to isolate the migration schema")
            assert connection.scalar(sa.text("SELECT to_regclass('alembic_version')")) is None
            config.attributes["connection"] = connection
            command.upgrade(config, "20261220_0003")
            assert (
                connection.scalar(sa.text("SELECT version_num FROM alembic_version"))
                == "20261220_0003"
            )
            assert len(sa.inspect(connection).get_table_names(schema=schema)) == 18
            command.upgrade(config, "head")
            _assert_head(connection, schema)

            # Downgrade only the isolated schema, never the caller's populated database.
            command.downgrade(config, "20261217_0001")
            assert len(sa.inspect(connection).get_table_names(schema=schema)) == 14
            uid = uuid4()
            connection.execute(
                sa.text(
                    "insert into users(id,username,display_name,role) values (:uid,'fixture','Test','employee')"
                ),
                {"uid": uid},
            )
            command.upgrade(config, "20261219_0002")
            conversation = uuid4()
            connection.execute(
                sa.text(
                    "insert into conversations(id,user_id,title) values (:id,:uid,'preserved')"
                ),
                {"uid": uid, "id": conversation},
            )
            for rev in ["head", "20261219_0002", "head"]:
                if rev == "head":
                    command.upgrade(config, rev)
                    assert connection.scalar(sa.text("select employee_no from users")) is None
                else:
                    command.downgrade(config, rev)
                assert (
                    connection.scalar(
                        sa.text("select id from conversations where user_id=:id"), {"id": uid}
                    )
                    == conversation
                )
            assert connection.scalar(sa.text("select id from users")) == uid
            connection.execute(
                sa.text("insert into conversations(id,user_id,title) values (:id,:uid,'test')"),
                {"uid": uid, "id": uuid4()},
            )
            command.downgrade(config, "20261217_0001")
            assert connection.scalar(sa.text("select id from users")) == uid
            assert connection.scalar(sa.text("select to_regclass('conversations')")) is None
            command.upgrade(config, "head")
            assert connection.scalar(sa.text("select count(*) from conversations")) == 0
            if not transaction.is_active or connection.scalar(
                sa.text("SELECT current_schemas(false)")
            ) != [schema]:
                raise RuntimeError("Lost the isolated schema, refusing downgrade")
            command.downgrade(config, "base")
            # Alembic keeps its own empty version table and its PK index at base.
            assert sa.inspect(connection).get_table_names(schema=schema) == ["alembic_version"]
            assert connection.scalar(sa.text("SELECT count(*) FROM alembic_version")) == 0
            assert (
                connection.scalar(
                    sa.text(
                        "SELECT count(*) FROM pg_class WHERE relnamespace = current_schema()::regnamespace "
                        "AND relname NOT IN ('alembic_version', 'alembic_version_pkc')"
                    )
                )
                == 0
            )
            assert (
                connection.scalar(
                    sa.text(
                        "SELECT count(*) FROM pg_proc WHERE pronamespace = current_schema()::regnamespace"
                    )
                )
                == 0
            )
            command.upgrade(config, "head")
            _assert_head(connection, schema)
            assert transaction.is_active
        finally:
            transaction.rollback()

        assert not sa.inspect(connection).has_schema(schema)
