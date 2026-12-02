import re
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from minemydinner.agent.records import PlanningRecorder
from minemydinner.models import LlmCall
from tests.planningfakes import rollback_session_factory
from tests.recorded import calls_in_test, latest_run, run_count_in_test, runs_in_test


def start_run(session) -> int:
    return PlanningRecorder(rollback_session_factory(session)).start("t", {}, [], "p", "t", False)


@pytest.fixture
def recorded_run(session) -> int:
    return start_run(session)


def test_latest_run_sees_only_this_tests_rows(session):
    assert latest_run(session) is None
    first = start_run(session)
    second = start_run(session)
    assert latest_run(session).id == second
    assert [r.id for r in runs_in_test(session)] == [first, second]
    assert run_count_in_test(session) == 2


def test_latest_run_is_none_when_the_test_wrote_none(session):
    assert latest_run(session) is None and runs_in_test(session) == []
    assert run_count_in_test(session) == 0


def test_calls_in_test_sees_only_this_tests_rows(session):
    assert calls_in_test(session) == []
    rows = [
        LlmCall(task=name, provider="p", model="m", success=True, cost_estimate=Decimal("0"))
        for name in ("a", "b")
    ]
    session.add_all(rows)
    session.flush()
    assert [c.id for c in calls_in_test(session)] == [rows[0].id, rows[1].id]
    assert [c.task for c in calls_in_test(session)] == ["a", "b"]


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
