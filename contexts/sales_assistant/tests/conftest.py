"""Run marketing integration tests against the team's dedicated MySQL test schema."""

import pytest
from sqlalchemy import delete, text
from sqlalchemy.engine import make_url

from shared.infrastructure.db.models import Course, Lead, SalesMessage, TeachingMessage
from tests.conftest import _derive_test_url
from tests.conftest import engine as mysql_test_engine  # noqa: F401 (pytest fixture)


@pytest.fixture(scope="session")
def test_database_url():
    url = _derive_test_url()
    target = make_url(url)
    if target.get_backend_name() != "mysql" or target.database != "mbz_test":
        pytest.fail("营销数据库测试仅允许使用独立的 MySQL mbz_test 库。")
    return url


@pytest.fixture
def sales_db(mysql_test_engine):  # noqa: F811 (pytest injects the shared fixture)
    engine = mysql_test_engine
    tables = (SalesMessage, TeachingMessage, Lead, Course)
    with engine.begin() as conn:
        for model in tables:
            conn.execute(delete(model))
    try:
        yield engine
    finally:
        with engine.begin() as conn:
            conn.execute(text("DROP TRIGGER IF EXISTS reject_assistant"))
            for model in tables:
                conn.execute(delete(model))
