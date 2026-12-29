"""Counts read off a plan or a request, shared by the main agent's tools."""

from collections.abc import Sequence

from minemydinner.agent.request import COUNT_FIELDS
from minemydinner.planning.composition import count_categories


def present_counts(dishes: Sequence[dict]) -> dict:
    """The plan's counts: `count_categories` of the dishes' types."""
    return count_categories(r["dish_type"] for r in dishes)


def states_counts(fields: dict) -> bool:
    """Whether `fields` (a request, or the people facts) state any count."""
    return any(fields.get(name) is not None for name in COUNT_FIELDS)
