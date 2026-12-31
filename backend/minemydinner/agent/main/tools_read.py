"""The main agent's read tools. Each opens its own session, reads the meal's constraints from
the thread's state and returns a JSON-serialisable dict with diner labels only, never a
person's name."""

import dataclasses

from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, tool
from sqlalchemy.orm import Session

from minemydinner.agent.main.context import label_table, rule_text, self_diner_id
from minemydinner.agent.main.state import MainDeps
from minemydinner.agent.plan_card import meal_constraints
from minemydinner.dish_types import PlannerDishType
from minemydinner.planning.context import (
    MEAL_CODE,
    MEAL_KEY,
    MealConstraints,
    load_planning_context,
)
from minemydinner.planning.dish_memory import dish_memory, hit_notes, memory_fields
from minemydinner.planning.inventory import inventory_snapshot
from minemydinner.planning.search import BlockedHit, RecipeHit, recipe_detail, search_recipes
from minemydinner.planning.tools import run_tool

SEARCH_RECIPES = "search_recipes"
GET_RECIPE = "get_recipe"
GET_INVENTORY = "get_inventory"
SEARCH_LIMIT = 20
_HIT_FIELDS = [f.name for f in dataclasses.fields(RecipeHit)]
def _constraints(session: Session, state: dict) -> MealConstraints:
    """The meal's constraints from the thread's state; the user alone when no plan exists."""
    if state.get("constraints"):
        return meal_constraints(state)
    me = self_diner_id(session)
    return MealConstraints(diner_ids=(me,) if me is not None else ())


def _blocked(session: Session, state: dict, hit: BlockedHit) -> list[dict]:
    return diner_conflicts(session, state, hit.conflicts)


def diner_conflicts(session: Session, state: dict, conflicts: list[dict]) -> list[dict]:
    """Rule conflicts (`BlockedHit.conflicts`, by diner key) as the model reads them: each
    diner's label and the rule's text, once each."""
    table = label_table(session, state)
    locale = state.get("locale") or "en"
    found: list[dict] = []
    for conflict in conflicts:
        key = conflict["diner_key"]
        entry = {
            "diner": MEAL_CODE if key == MEAL_KEY else table.label_for(key),
            "rule": rule_text(
                session,
                locale,
                conflict.get("allergen"),
                conflict.get("ingredient_id"),
                conflict.get("text"),
            ),
        }
        if entry not in found:
            found.append(entry)
    return found


@tool(
    SEARCH_RECIPES,
    description=(
        "Search the recipe library. Dishes a diner of the meal cannot eat are included, "
        "marked: blocked lists each diner and the rule that blocks the dish, and "
        "unknown_allergens lists ingredient lines whose allergens could not be checked. Both "
        "are empty when the dish is free to use. Returns up to 20 hits, each with missing "
        "ingredients, missing cookware, expiring stock it uses and dislikes, plus "
        "semantic_paused (true when meaning-based search was unavailable) and "
        "unresolved_must_use (must_use names the dictionary does not know). Each hit also "
        "carries rating (the user's score 1-5, or null) and notes (the dish's newest notes; "
        "complaint true marks something that went wrong, a note without it is read from its "
        "text)."
    ),
)
def search_recipes_tool(
    runtime: ToolRuntime[MainDeps],
    query: str | None = None,
    dish_type: PlannerDishType | None = None,
    max_time: int | None = None,
    must_use: list[str] | None = None,
) -> dict:
    deps = runtime.context
    state = runtime.state

    def body(session: Session) -> dict:
        ctx = load_planning_context(session, _constraints(session, state))
        result = search_recipes(
            session,
            deps.client,
            ctx,
            query=query,
            max_time=max_time,
            must_use=must_use or None,
            dish_types=[dish_type] if dish_type else None,
            limit=SEARCH_LIMIT,
            show_blocked=True,
        )
        memory = dish_memory(session, deps.store, [h.id for h in result.hits])
        hits = []
        for hit in result.hits:
            assert isinstance(hit, BlockedHit)
            hits.append(
                {
                    **{name: getattr(hit, name) for name in _HIT_FIELDS},
                    "blocked": _blocked(session, state, hit),
                    "unknown_allergens": list(hit.blocked_unknown),
                    **hit_notes(memory, hit.id),
                }
            )
        return {
            "hits": hits,
            "semantic_paused": result.semantic_paused,
            "unresolved_must_use": result.unresolved_must_use,
            **memory_fields(memory),
        }

    out = run_tool(deps, body)
    _record_unavailable(deps, state, out, "main_search")
    return out


def _record_unavailable(deps: MainDeps, state: dict, out: dict, where: str) -> None:
    """Record that a tool's result came without the notes. Call once the tool's session is
    closed: the recorder opens a session of its own."""
    run_id = state.get("turn_run_id")
    if out.get("memory_unavailable") and run_id is not None:
        deps.recorder.add_event(run_id, {"kind": "memory_unavailable", "where": where})


@tool(
    GET_RECIPE,
    description=(
        "Read one recipe: lines, cookware, tags, and a short steps summary, with rating (the "
        "user's score 1-5, or null) and notes (the dish's newest notes, as in search_recipes). "
        'Returns {"error": "not_found"} for an unknown id.'
    ),
)
def get_recipe(runtime: ToolRuntime[MainDeps], recipe_id: int) -> dict:
    deps = runtime.context

    def body(session: Session) -> dict:
        detail = recipe_detail(session, recipe_id)
        if detail is None:
            return {"error": "not_found"}
        memory = dish_memory(session, deps.store, [recipe_id])
        return {
            **detail,
            "rating": memory[recipe_id]["rating"],
            **hit_notes(memory, recipe_id),
            **memory_fields(memory),
        }

    out = run_tool(deps, body)
    _record_unavailable(deps, runtime.state, out, "main_recipe")
    return out


@tool(
    GET_INVENTORY,
    description=(
        "List what is in stock: ingredients with amounts and expiry dates, the always-in-stock "
        "list, and the owned cookware."
    ),
)
def get_inventory(runtime: ToolRuntime[MainDeps]) -> dict:
    return run_tool(runtime.context, lambda session: inventory_snapshot(session))


READ_TOOLS: list[BaseTool] = [search_recipes_tool, get_recipe, get_inventory]
