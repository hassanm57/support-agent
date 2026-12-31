import hashlib
import os
import re

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app import search
from app.config import get_settings
from app.ingest import ingest
from app.llm import LLMResult, ToolCall
from app.seed import seed

# A separate database, so tests never touch the demo data. Set TEST_DB_NAME per
# process to run several test groups at once.
TEST_DB = os.environ.get("TEST_DB_NAME", "supportdesk_test")
if not TEST_DB.startswith("supportdesk_test") or not TEST_DB.isidentifier():
    raise RuntimeError("TEST_DB_NAME must start with 'supportdesk_test'")


def fake_embedding(text_: str) -> list[float]:
    """Bag of hashed words: good enough to rank policies without downloading a model."""
    vector = [0.0] * 384
    for word in re.findall(r"[a-z]{3,}", text_.lower()):
        vector[int(hashlib.md5(word.rstrip("s").encode()).hexdigest(), 16) % 384] += 1
    return vector if any(vector) else [1.0] * 384


class FakeLLM:
    """Replays scripted results. A string is a reply; a tuple is a tool call."""

    model = "fake"

    def __init__(self, *script):
        self.script = list(script)
        self.requests = []

    def chat(self, messages, tools=None, schema=None, **_):
        self.requests.append({"messages": messages, "tools": tools})
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        if isinstance(step, str):
            return LLMResult(step, [], 10, 5)
        name, arguments = step
        return LLMResult("", [ToolCall(f"call-{len(self.requests)}", name, arguments)], 10, 5)


@pytest.fixture(scope="session")
def engine():
    search.embed_query = fake_embedding
    search.embed_documents = lambda texts: [fake_embedding(t) for t in texts]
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
        ingest(session)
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
