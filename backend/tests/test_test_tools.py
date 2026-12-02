import re
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from minemydinner.agent.records import PlanningRecorder
from minemydinner.models import Base, LlmCall
from minemydinner.seed import seed_all
from tests.conftest import SEED_TABLES
from tests.planningfakes import rollback_session_factory
from tests.recipefakes import restore_seed
from tests.recorded import (
    calls_in_test,
    latest_run,
    mark_start,
    run_count_in_test,
    runs_in_test,
)


def start_run(session) -> int:
    return PlanningRecorder(rollback_session_factory(session)).start("t", {}, [], "p", "t", False)


@pytest.fixture
def recorded_run(session) -> int:
    return start_run(session)


def test_latest_run_sees_only_this_tests_rows(session):
    earlier = start_run(session)
    mark_start(session)
    assert latest_run(session) is None
    first = start_run(session)
    second = start_run(session)
    assert earlier < first
    assert latest_run(session).id == second
    assert [r.id for r in runs_in_test(session)] == [first, second]
    assert run_count_in_test(session) == 2
    assert earlier not in {r.id for r in runs_in_test(session)}


def test_latest_run_is_none_when_the_test_wrote_none(session):
    start_run(session)
    mark_start(session)
    assert latest_run(session) is None and runs_in_test(session) == []
    assert run_count_in_test(session) == 0


def test_calls_in_test_sees_only_this_tests_rows(session):
    earlier = LlmCall(task="old", provider="p", model="m", success=True, cost_estimate=Decimal("0"))
    session.add(earlier)
    session.flush()
    mark_start(session)
    assert calls_in_test(session) == []
    rows = [
        LlmCall(task=name, provider="p", model="m", success=True, cost_estimate=Decimal("0"))
        for name in ("a", "b")
    ]
    session.add_all(rows)
    session.flush()
    assert [c.id for c in calls_in_test(session)] == [rows[0].id, rows[1].id]
    assert [c.task for c in calls_in_test(session)] == ["a", "b"]
    assert earlier.id not in {c.id for c in calls_in_test(session)}


def test_rows_written_by_a_fixture_count_as_this_tests(session, recorded_run):
    assert latest_run(session).id == recorded_run


def test_helpers_refuse_a_session_without_marks(engine):
    with Session(engine) as other:
        with pytest.raises(RuntimeError, match="no test marks"):
            latest_run(other)


ALLOWED = {"recorded.py", "test_llm_client.py", "test_planning_eval.py"}
# test_llm_client.py and test_planning_eval.py commit through their own factories and keep
# their own id watermarks; recorded.py holds the helpers.
WHOLE_TABLE = re.compile(r"select\((PlanningRun|LlmCall)\)|select_from\((PlanningRun|LlmCall)\)")


def test_no_test_reads_a_whole_record_table():
    found = [
        f"{path.name}:{number}"
        for path in sorted(Path(__file__).parent.glob("*.py"))
        if path.name not in ALLOWED
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if WHOLE_TABLE.search(line)
    ]
    assert found == [], "read run records through tests/recorded.py: " + ", ".join(found)


def table_rows(connection, names) -> dict[str, list[dict]]:
    """Rows of each table, ordered by primary key, as dicts."""
    rows = {}
    for name in names:
        table = Base.metadata.tables[name]
        statement = select(table).order_by(*table.primary_key.columns)
        rows[name] = [dict(row) for row in connection.execute(statement).mappings()]
    return rows


def test_seed_all_writes_only_the_snapshot_tables(engine):
    tables = Base.metadata.sorted_tables

    def counts(connection) -> dict[str, int]:
        return {t.name: connection.scalar(select(func.count()).select_from(t)) for t in tables}

    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            before = counts(connection)
            with Session(bind=connection) as seeding:
                seed_all(seeding)
                seeding.flush()
            after = counts(connection)
        finally:
            transaction.rollback()
    assert {name for name in before if before[name] != after[name]} == set(SEED_TABLES)


def by_names(rows: dict[str, list[dict]]) -> dict:
    """The seeded rows with ids replaced by names, so two seedings compare equal."""
    ingredient_names = {row["id"]: row["name_zh"] for row in rows["ingredients"]}
    ingredients = {
        row["name_zh"]: {
            **{k: v for k, v in row.items() if k not in ("id", "parent_id")},
            "parent": ingredient_names.get(row["parent_id"]),
        }
        for row in rows["ingredients"]
    }
    cookware = {
        row["name_zh"]: {k: v for k, v in row.items() if k != "id"} for row in rows["cookware"]
    }
    always = sorted(ingredient_names[row["ingredient_id"]] for row in rows["always_in_stock"])
    diners = sorted((row["display_name"], row["is_self"]) for row in rows["diners"])
    return {"ingredients": ingredients, "cookware": cookware, "always": always, "diners": diners}


def test_restored_seed_equals_seed_all(engine, seed_snapshot):
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            with Session(bind=connection) as restoring:
                restore_seed(restoring, seed_snapshot)
            restored = table_rows(connection, SEED_TABLES)
        finally:
            transaction.rollback()
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            with Session(bind=connection) as seeding:
                seed_all(seeding)
                seeding.flush()
            seeded = table_rows(connection, SEED_TABLES)
        finally:
            transaction.rollback()
    assert restored == seed_snapshot
    assert all(restored[name] for name in SEED_TABLES)
    assert by_names(restored) == by_names(seeded)
