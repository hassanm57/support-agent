import os

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.seed import seed

# A separate database, so tests never touch the demo data. Set TEST_DB_NAME per
# process to run several test groups at once.
TEST_DB = os.environ.get("TEST_DB_NAME", "supportdesk_test")
if not TEST_DB.startswith("supportdesk_test") or not TEST_DB.isidentifier():
    raise RuntimeError("TEST_DB_NAME must start with 'supportdesk_test'")


@pytest.fixture(scope="session")
def engine():
    settings = get_settings()
    admin = create_engine(
        settings.database_url, isolation_level="AUTOCOMMIT", connect_args={"connect_timeout": 3}
    )
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)"))
        conn.execute(text(f"CREATE DATABASE {TEST_DB}"))

    config = Config("alembic.ini")
    config.attributes["url"] = settings.url_for(TEST_DB)
    command.upgrade(config, "head")

    test_engine = create_engine(settings.url_for(TEST_DB))
    with Session(test_engine) as session, session.begin():
        seed(session)
    yield test_engine
    test_engine.dispose()
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)"))
    admin.dispose()


@pytest.fixture
def session(engine):
    """Each test runs in a transaction that is rolled back."""
    with engine.connect() as conn:
        transaction = conn.begin()
        with Session(conn, join_transaction_mode="create_savepoint") as s:
            yield s
        transaction.rollback()
