import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from langgraph.store.memory import InMemoryStore
from sqlalchemy import Engine, create_engine, event, func, select
from sqlalchemy.orm import Session

from minemydinner.agent.checkpoint import open_checkpointer, open_store
from minemydinner.api.deps import get_store
from minemydinner.db import get_session
from minemydinner.main import app
from minemydinner.models import Base
from minemydinner.seed import seed_all
from minemydinner.settings import Settings, get_settings
from tests.recorded import mark_start

# Tests read dates in one fixed zone, whatever the machine's zone (memory_v3 spec, goal 3).
# Set before any test runs and with the cached settings cleared, so get_settings() and every
# Settings() built in a test see it.
TEST_TIME_ZONE = "Asia/Shanghai"
os.environ["APP_TIME_ZONE"] = TEST_TIME_ZONE
get_settings.cache_clear()

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def test_settings() -> Settings:
    return Settings(_env_file=None)


@pytest.fixture(scope="session")
def engine(test_settings: Settings) -> Iterator[Engine]:
    config = Config(REPO_ROOT / "backend" / "alembic.ini")
    config.set_main_option("sqlalchemy.url", test_settings.test_database_url)
    command.upgrade(config, "head")
    # Create the checkpoint tables before any test opens a transaction: their setup runs
    # CREATE INDEX CONCURRENTLY, which waits for every open transaction, so on an empty
    # database (CI) it would wait forever for the test's own session.
    with open_checkpointer(test_settings.test_database_url):
        pass
    # The Store's setup also runs CREATE INDEX CONCURRENTLY, so it goes here too.
    with open_store(test_settings.test_database_url):
        pass
    test_engine = create_engine(test_settings.test_database_url)
    yield test_engine
    test_engine.dispose()


# The tables seed_all writes, in insert order.
SEED_TABLES = ("ingredients", "cookware", "always_in_stock", "diners")


@pytest.fixture(scope="session")
def seed_snapshot(engine: Engine) -> dict[str, list[dict]]:
    """The rows the real seed_all writes, read once per session; nothing is committed."""
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            filled = [
                name
                for name in SEED_TABLES
                if connection.scalar(select(func.count()).select_from(Base.metadata.tables[name]))
            ]
            if filled:
                pytest.fail(
                    "The test database's seed tables must be empty: " + ", ".join(filled)
                    + " already hold rows."
                )
            with Session(bind=connection) as seeding:
                seed_all(seeding)
                seeding.flush()
            snapshot = {}
            for name in SEED_TABLES:
                table = Base.metadata.tables[name]
                statement = select(table).order_by(*table.primary_key.columns)
                snapshot[name] = [dict(row) for row in connection.execute(statement).mappings()]
        finally:
            transaction.rollback()
    return snapshot


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    """A session whose work is rolled back after each test."""
    with engine.connect() as connection:
        transaction = connection.begin()
        with Session(bind=connection, join_transaction_mode="create_savepoint") as test_session:
            mark_start(test_session)
            yield test_session
        transaction.rollback()


@pytest.fixture
def memory_store() -> InMemoryStore:
    """A fresh in-memory Store per test; API tests inspect what was written to it."""
    return InMemoryStore()


@pytest.fixture
def client(session: Session, memory_store: InMemoryStore) -> Iterator[TestClient]:
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_store] = lambda: memory_store
    yield TestClient(app, base_url="http://localhost")
    app.dependency_overrides.clear()


class QueryCounter:
    count = 0


@pytest.fixture
def count_queries(session: Session):
    """Count the SQL statements run on the test connection inside a `with` block."""

    @contextmanager
    def counting() -> Iterator[QueryCounter]:
        counter = QueryCounter()

        def on_execute(*_args) -> None:
            counter.count += 1

        bind = session.get_bind()
        event.listen(bind, "before_cursor_execute", on_execute)
        try:
            yield counter
        finally:
            event.remove(bind, "before_cursor_execute", on_execute)

    return counting


@pytest.fixture(scope="session")
def test_database_url(test_settings: Settings) -> str:
    return test_settings.test_database_url


@pytest.fixture
def fake_planning_llm():
    from tests.planningfakes import FakePlanningLLM

    return FakePlanningLLM("other")
