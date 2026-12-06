import pytest

from minemydinner.agent.default_table import (
    BUILTIN_TABLE,
    load_default_table,
    save_default_table,
)
from minemydinner.agent.request import (
    ParsedRequest,
    apply_defaults,
    default_composition,
    request_problem,
)


@pytest.mark.parametrize(
    ("headcount", "expected"),
    [(1, (1, 0)), (2, (2, 0)), (3, (2, 1)), (4, (2, 1)), (5, (3, 1)), (8, (3, 1))],
)
def test_builtin_table_matches_today(headcount, expected):
    assert default_composition(headcount) == expected


def test_load_falls_back_to_builtin(session):
    assert load_default_table(session) == BUILTIN_TABLE


def test_saved_table_drives_defaults(session):
    rows = ((1, 0), (2, 0), (3, 0), (2, 1), (3, 1), (3, 1))
    save_default_table(session, rows)
    table = load_default_table(session)
    assert table == rows
    spec, *_ = apply_defaults(ParsedRequest(headcount=3), table=table)
    assert (spec.dishes, spec.soups) == (3, 0)


def test_six_or_more_uses_the_last_row():
    table = ((1, 0), (2, 0), (2, 1), (2, 1), (3, 1), (4, 2))
    assert default_composition(6, table) == (4, 2)
    assert default_composition(11, table) == (4, 2)
    assert default_composition(0, table) == (1, 0)


def test_request_problem_uses_the_given_table():
    request = ParsedRequest(
        headcount=3, meat_dishes=1, meat_bound="at_least", soups=2, staples=1
    )
    assert request_problem(request) is None
    table = ((1, 0), (2, 0), (10, 2), (2, 1), (3, 1), (3, 1))
    assert request_problem(request, table=table) == "too_many"
