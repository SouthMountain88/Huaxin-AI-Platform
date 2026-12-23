import pytest
from pydantic import ValidationError

from app.core.config import Settings


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://app:x@127.0.0.1:17433/foreign",
        "postgresql+psycopg://huaxin_v11_test:x@localhost:17433/huaxin_v11_test",
        "postgresql+psycopg://huaxin_v11_test:x@127.0.0.1:17433/huaxin_v11_test?host=example.invalid",
        "postgresql+psycopg://huaxin_v11_test:x@127.0.0.1:17432/huaxin_v11_test",
    ],
)
def test_reject_non_fixture_db(url):
    with pytest.raises(ValidationError):
        Settings(env="test", database_url=url)
