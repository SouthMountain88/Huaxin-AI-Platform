"""Create and remove only our new random schema inside the test database."""

from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import sqlalchemy as sa
from alembic.config import Config

from alembic import command
from app.core.config import get_settings
from app.db.session import get_engine


@contextmanager
def isolated():
    cfg = get_settings()
    assert cfg.env == "test"
    schema = "p2_" + uuid4().hex
    with get_engine().begin() as conn:
        assert conn.scalar(sa.text("SELECT current_database()")) == "huaxin_v11_test"
        conn.execute(sa.schema.CreateSchema(schema))
    engine = sa.create_engine(
        cfg.database_url,
        hide_parameters=True,
        pool_size=6,
        max_overflow=5,
        connect_args={
            "options": f"-c search_path={schema} -c timezone=UTC -c lock_timeout=4000 -c statement_timeout=10000"
        },
    )
    try:
        with engine.begin() as conn:
            assert conn.scalar(sa.text("select current_schema()")) == schema
            config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
            config.attributes["connection"] = conn
            command.upgrade(config, "head")
        yield engine
    finally:
        engine.dispose()
        with get_engine().begin() as conn:
            conn.execute(sa.schema.DropSchema(schema, cascade=True))
