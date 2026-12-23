from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import get_settings


@lru_cache
def get_engine():
    return create_engine(
        get_settings().database_url,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={
            "connect_timeout": 4,
            "options": "-c timezone=UTC -c lock_timeout=4000 -c statement_timeout=10000",
        },
        pool_size=5,
        max_overflow=5,
        pool_timeout=5,
    )


def get_db():
    with Session(get_engine(), expire_on_commit=False) as session:
        yield session
