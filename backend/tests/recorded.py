"""Read the run records and model calls a test wrote, without scanning the whole table.

The test database keeps thousands of evaluation rows on purpose, so a read with no LIMIT is
slow. The `session` fixture marks the highest ids when it opens; these helpers read only the
rows above those marks.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from minemydinner.models import LlmCall, PlanningRun

MARKS_KEY = "test_marks"


def mark_start(session: Session) -> None:
    session.info[MARKS_KEY] = {
        "planning_runs": session.scalar(select(func.coalesce(func.max(PlanningRun.id), 0))),
        "llm_calls": session.scalar(select(func.coalesce(func.max(LlmCall.id), 0))),
    }


def _mark(session: Session, table: str) -> int:
    marks = session.info.get(MARKS_KEY)
    if marks is None:
        raise RuntimeError("session has no test marks")
    return marks[table]


def latest_run(session: Session) -> PlanningRun | None:
    return session.scalars(
        select(PlanningRun)
        .where(PlanningRun.id > _mark(session, "planning_runs"))
        .order_by(PlanningRun.id.desc())
        .limit(1)
    ).first()


def runs_in_test(session: Session) -> list[PlanningRun]:
    return list(
        session.scalars(
            select(PlanningRun)
            .where(PlanningRun.id > _mark(session, "planning_runs"))
            .order_by(PlanningRun.id)
        )
    )


def run_count_in_test(session: Session) -> int:
    return session.scalar(
        select(func.count()).select_from(PlanningRun).where(
            PlanningRun.id > _mark(session, "planning_runs")
        )
    )


def calls_in_test(session: Session) -> list[LlmCall]:
    return list(
        session.scalars(
            select(LlmCall).where(LlmCall.id > _mark(session, "llm_calls")).order_by(LlmCall.id)
        )
    )
