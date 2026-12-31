"""Throwaway databases with the demo data, so tests and evals never touch the real one."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.ingest import ingest
from app.seed import seed

ROOT = Path(__file__).parent.parent


@contextmanager
def scratch_database(name: str, chunking: str = "document") -> Iterator[Engine]:
    if not name.startswith(("supportdesk_test", "supportdesk_eval")) or not name.isidentifier():
        raise ValueError(f"Refusing to create and drop a database called {name!r}")
    settings = get_settings()
    admin = create_engine(
        settings.database_url, isolation_level="AUTOCOMMIT", connect_args={"connect_timeout": 3}
    )
    drop = text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
    with admin.connect() as conn:
        conn.execute(drop)
        conn.execute(text(f"CREATE DATABASE {name}"))
    engine = create_engine(settings.url_for(name))
    try:
        config = Config(ROOT / "alembic.ini")
        config.set_main_option("script_location", str(ROOT / "migrations"))
        config.attributes["url"] = settings.url_for(name)
        command.upgrade(config, "head")
        with Session(engine) as session, session.begin():
            seed(session)
            ingest(session, chunking)
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(drop)
        admin.dispose()


@contextmanager
def rolled_back_session(engine: Engine) -> Iterator[Session]:
    """A session whose commits are all undone at the end."""
    with engine.connect() as conn:
        transaction = conn.begin()
        with Session(conn, join_transaction_mode="create_savepoint") as session:
            yield session
        transaction.rollback()
