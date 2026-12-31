import hashlib
import os
import re

import pytest

from app import search
from app.llm import LLMResult, ToolCall
from app.scratch_db import rolled_back_session, scratch_database

# A separate database, so tests never touch the demo data. Set TEST_DB_NAME per
# process to run several test groups at once.
TEST_DB = os.environ.get("TEST_DB_NAME", "supportdesk_test")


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
    with scratch_database(TEST_DB) as test_engine:
        yield test_engine


@pytest.fixture
def session(engine):
    """Each test runs in a transaction that is rolled back."""
    with rolled_back_session(engine) as s:
        yield s
