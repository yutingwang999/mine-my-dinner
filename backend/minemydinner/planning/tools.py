"""LangChain tools the planner calls. Each tool opens its own session from the run's
dependencies and returns a JSON-serialisable dict: diner codes only, no person names and
no recipe source text. The hard exclusions are enforced in code; these descriptions only
tell the model what code already does."""

import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Annotated, Any, Literal

from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, tool
from langgraph.store.base import BaseStore
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from minemydinner.agent.labels import current_table
from minemydinner.constants import CATEGORIES, STOCK_LEVELS
from minemydinner.dish_types import PlannerDishType
from minemydinner.llm.client import LLMClient
from minemydinner.models import Recipe
from minemydinner.planning.context import MealConstraints, load_planning_context
from minemydinner.planning.dish_memory import dish_memory, hit_notes, memory_fields
from minemydinner.planning.fingerprint import spec_fingerprint
from minemydinner.planning.inventory import (
    InventoryChange,
    inventory_snapshot,
    meal_preferences,
    update_inventory,
)
from minemydinner.planning.search import FIRM_TIME_SOURCES, recipe_detail, search_recipes
from minemydinner.planning.stock import compute_missing as stock_compute_missing
from minemydinner.planning.stock import missing_cookware

logger = logging.getLogger(__name__)

# The field that ends a favourite's shortlist candidate or search hit on the agent engine.
FAVOURITE_MARK = "saved_plans_90d"


@dataclass
class PlannerDeps:
    """The agent's runtime context (`context_schema=PlannerDeps`)."""

    session_factory: sessionmaker[Session]
    client: LLMClient
    constraints: MealConstraints
    mode: str
    # Query embeddings for this planning run, so a repeated search query is embedded once.
    query_vectors: dict[str, list[float]] = field(default_factory=dict)
    # The request's named ingredients (PlanSpec), so search ranks and filters as the
    # shortlist does: must_use and prefer_use rank, all_use filters.
    must_use: list[str] = field(default_factory=list)
    all_use: list[str] = field(default_factory=list)
    prefer_use: list[str] = field(default_factory=list)
    # The request's filters, so a search respects the request as the shortlist does: the
    # time limit and the recency filter always apply (the stricter value wins), and the
    # query fills in when the model passes none.
    time_limit_min: int | None = None
    exclude_recent_days: int | None = None
    query: str | None = None
    # The memory Store, set only on the agent engine: search hits then carry the dish's notes.
    memory_store: BaseStore | None = None
    # Called with where the read failed ("planner_search") when the memory Store cannot be
    # read, so the run record gets an event; set only on the agent engine.
    on_memory_unavailable: Callable[[str], None] | None = None
    # Agent engine, when the request's favourites switch is set: every favourite dish found,
    # recipe id to its saved plans in the last 90 days. A search hit of one with no missing
    # cookware then ends with "saved_plans_90d".
    favourites: dict[int, int] | None = None


def _stricter(*limits: int | None) -> int | None:
    """The shortest time limit given, or None."""
    given = [limit for limit in limits if limit is not None]
    return min(given) if given else None


def _longer(*days: int | None) -> int | None:
    """The longest recency window given (more dishes avoided), or None."""
    given = [n for n in days if n is not None]
    return max(given) if given else None


def _names(*groups: Sequence[str] | None) -> list[str]:
    """The non-blank names of every group, once each, in order."""
    return list(dict.fromkeys(n for group in groups for n in group or () if n.strip()))


def _squeezed(text: str) -> str:
    """Text folded for the title rule: lower case, with no whitespace."""
    return "".join(text.casefold().split())


def names_title(query: str, title: str) -> bool:
    """The query names a recipe title (design 5.2, 2026-11-22): the query, with whitespace
    removed and case ignored, contains the whole title, likewise folded, of at least two
    characters. "把肉丝换成红烧排骨" names 红烧排骨; "排骨" does not."""
    folded = _squeezed(title)
    return len(folded) >= 2 and folded in _squeezed(query)


def over_time_limit(
    session: Session, deps: "PlannerDeps", ctx: Any, query: str | None
) -> list[dict]:
    """The dishes `query` (the search's query) or the request's own query names whose stated
    or user-given time is over the request's time limit, which the search therefore left out:
    listed apart so the model never calls them "not in the library". The request's query is
    checked too, so a dish the user named is listed even when the model searched other words.
    The request's other hard rules (diners' rules, fridge-only, every dish must use) still
    apply; such a dish is never addable under the limit."""
    limit = deps.time_limit_min
    queries = [q for q in (query, deps.query) if q and q.strip()]
    if limit is None or not queries:
        return []
    rows = session.execute(
        select(Recipe.id, Recipe.title).where(
            Recipe.time_source.in_(FIRM_TIME_SOURCES), Recipe.time_min > limit
        )
    ).all()
    named = [
        recipe_id
        for recipe_id, title in rows
        if any(names_title(q, title) for q in queries)
    ]
    if not named:
        return []
    allowed = search_recipes(
        session,
        None,
        ctx,
        limit=None,
        only_ids=named,
        must_use=_names(deps.all_use) or None,
        makeable_only=deps.mode == "fridge_only",
    ).hits
    return [{"id": h.id, "title": h.title, "time_min": h.time_min} for h in allowed]


def _default(value: Any) -> Any:
    if isinstance(value, date):
        return value.isoformat()
    if hasattr(value, "__dataclass_fields__"):
        return {name: getattr(value, name) for name in value.__dataclass_fields__}
    raise TypeError(f"not serialisable: {type(value)}")


def _plain(value: Any) -> Any:
    """Turn a result into JSON-safe values (dates become ISO strings)."""
    return json.loads(json.dumps(value, default=_default))


Category = Literal[CATEGORIES]  # type: ignore[valid-type]
StockLevel = Literal[STOCK_LEVELS]  # type: ignore[valid-type]
# The "other" type (drinks, sauces) is never counted, so search cannot ask for it alone.
SearchDishType = PlannerDishType
MAX_EXCLUDE_IDS = 50
RecipeIds = Annotated[list[Annotated[int, Field(ge=1)]], Field(min_length=1, max_length=20)]


class GetInventoryArgs(BaseModel):
    category: Category | None = Field(
        default=None, description="Only ingredients of this category, or omit for all."
    )
    sort_by_expiry: bool = Field(
        default=False, description="Soonest expiry first; items without a date last."
    )


class SearchRecipesArgs(BaseModel):
    query: str | None = Field(
        default=None, max_length=200, description="Free-text query matched by meaning."
    )
    max_time: int | None = Field(
        default=None,
        ge=1,
        le=1440,
        description="Maximum cooking minutes; recipes with no time stay.",
    )
    tags: list[str] | None = Field(
        default=None,
        max_length=10,
        description="Preferred characteristics. Pass only when the user names one.",
    )
    must_use: list[str] | None = Field(
        default=None, max_length=10, description="Ingredient names the recipes must use."
    )
    exclude_recent_days: int | None = Field(
        default=None,
        ge=1,
        le=60,
        description="Skip dishes cooked in the last N days. Set only when the user asks.",
    )
    dish_type: SearchDishType | None = Field(
        default=None, description="Only dishes of this type, or omit for every type."
    )
    exclude_ids: list[Annotated[int, Field(ge=1)]] = Field(
        default_factory=list,
        max_length=MAX_EXCLUDE_IDS,
        description="Recipe ids already seen, to fetch the next batch. At most 50.",
    )


class GetRecipeArgs(BaseModel):
    recipe_id: int = Field(ge=1, description="Recipe id from a search result.")


class RecipeIdsArgs(BaseModel):
    recipe_ids: RecipeIds = Field(description="Recipe ids to check, 1 to 20.")


class InventoryChangeArg(BaseModel):
    name: str
    action: Literal["set", "remove"]
    count: int | None = Field(default=None, ge=0)
    level: StockLevel | None = None
    grams: float | None = Field(default=None, ge=0)
    expires_on: date | None = None


class UpdateInventoryArgs(BaseModel):
    changes: list[InventoryChangeArg] = Field(
        min_length=1, max_length=30, description="Stock changes to apply, 1 to 30."
    )


def run_tool(deps: PlannerDeps, body: Callable[[Session], dict]) -> dict:
    """Run a tool body in its own session. Any failure rolls back, is logged, and becomes
    an error payload with no exception text, so one bad call never aborts the agent."""
    try:
        with deps.session_factory() as session:
            try:
                return _plain(body(session))
            except Exception:
                session.rollback()
                raise
    except Exception:
        logger.exception("planner tool failed")
        return {"error": "tool_failed"}


def _known_ids(session: Session, recipe_ids: list[int]) -> tuple[list[int], list[int]]:
    found = set(session.scalars(select(Recipe.id).where(Recipe.id.in_(recipe_ids))))
    unique = list(dict.fromkeys(recipe_ids))
    return [i for i in unique if i in found], [i for i in unique if i not in found]


@tool(
    "get_inventory",
    args_schema=GetInventoryArgs,
    description=(
        "List what is in stock: ingredients with amounts and expiry dates, the always-in-stock "
        "list, and the owned cookware. Optionally filter by category or sort by expiry."
    ),
)
def get_inventory(
    runtime: ToolRuntime[PlannerDeps],
    category: str | None = None,
    sort_by_expiry: bool = False,
) -> dict:
    return run_tool(runtime.context, lambda s: inventory_snapshot(s, category, sort_by_expiry))


def _with_favourite_mark(hit: Any, favourites: dict[int, int]) -> Any:
    """A hit as a dict ending with "saved_plans_90d" when it is a favourite with no missing
    cookware (the planner could not choose one that misses cookware); any other hit as given."""
    data = hit if isinstance(hit, dict) else _default(hit)
    if data["id"] not in favourites or data["missing_cookware"]:
        return hit
    return {**data, FAVOURITE_MARK: favourites[data["id"]]}


@tool(
    "search_recipes",
    args_schema=SearchRecipesArgs,
    description=(
        "Search the recipe library. Dishes the selected diners cannot eat are already "
        "excluded by code; you cannot include them. tags are a preference that ranks "
        "matching dishes first, never a filter: pass tags only when the user names a "
        "characteristic. The request's time limit and recency filter always apply, and "
        "its query is used when you pass none; pass your own query to look for something "
        "else. Set max_time or exclude_recent_days only when the user asks for something "
        "stricter. dish_type limits the search to one type. Pass the ids you have already "
        "seen in exclude_ids to fetch the next batch. Returns up to 20 hits; each hit "
        "carries missing (required ingredients not in stock), missing_cookware (cookware "
        "the household does not own), uses_expiring (ingredients close to expiry it uses), "
        "and dislikes (soft dislikes it hits, by diner code). Hits with fewer missing items "
        "rank higher after relevance. In fridge-only mode only dishes with nothing "
        "missing are returned. Dishes using the ingredients the request names rank higher; when the "
        "request says every dish must use an ingredient, only dishes using it are returned. "
        "Also returns left_out_unknown_allergens (titles of "
        "dishes left out because an ingredient could not be checked), semantic_paused (true "
        "when meaning-based search was unavailable), unresolved_must_use (must_use names "
        "the dictionary does not know), and over_time_limit: dishes your query or the "
        "request's query names by their whole title that the request's time limit leaves "
        "out (id, title, time_min). They exist in the library but cannot be used under the time limit; never call them "
        "missing from the library."
    ),
)
def search_recipes_tool(
    runtime: ToolRuntime[PlannerDeps],
    query: str | None = None,
    max_time: int | None = None,
    tags: list[str] | None = None,
    must_use: list[str] | None = None,
    exclude_recent_days: int | None = None,
    dish_type: str | None = None,
    exclude_ids: list[int] | None = None,
) -> dict:
    deps = runtime.context
    own_query = bool(query and query.strip())

    def body(session: Session) -> dict:
        ctx = load_planning_context(session, deps.constraints)
        searched = query if own_query else deps.query
        result = search_recipes(
            session,
            deps.client,
            ctx,
            # A query the model passes wins and drops what it does not reach; otherwise the
            # request's query only ranks, as in the shortlist, so it never empties a search.
            query=searched,
            keep_unmatched=not own_query,
            max_time=_stricter(max_time, deps.time_limit_min),
            tags=tags,
            must_use=_names(must_use, deps.all_use) or None,
            # The user asked to avoid recent dishes; the model may widen that, never relax it.
            exclude_recent_days=_longer(exclude_recent_days, deps.exclude_recent_days),
            dish_types=[dish_type] if dish_type else None,
            exclude_ids=exclude_ids or (),
            query_vectors=deps.query_vectors,
            prefer_use=_names(deps.must_use, deps.prefer_use),
            makeable_only=deps.mode == "fridge_only",
        )
        hits: list = result.hits
        memory_out: dict = {}
        if deps.memory_store is not None:
            memory = dish_memory(session, deps.memory_store, [h.id for h in hits])
            hits = [{**_default(hit), **hit_notes(memory, hit.id)} for hit in hits]
            memory_out = memory_fields(memory)
        if deps.favourites:
            hits = [_with_favourite_mark(hit, deps.favourites) for hit in hits]
        return {
            "hits": hits,
            "left_out_unknown_allergens": [e.title for e in result.left_out_unknown_allergens],
            "semantic_paused": result.semantic_paused,
            "unresolved_must_use": result.unresolved_must_use,
            "over_time_limit": over_time_limit(session, deps, ctx, searched),
            **memory_out,
        }

    out = run_tool(deps, body)
    # Recorded once the tool's session is closed: the recorder opens a session of its own.
    if out.get("memory_unavailable") and deps.on_memory_unavailable is not None:
        deps.on_memory_unavailable("planner_search")
    return out


@tool(
    "get_recipe",
    args_schema=GetRecipeArgs,
    description=(
        "Read one recipe: lines, cookware, tags, and a short steps summary. Returns "
        '{"error": "not_found"} for an unknown id.'
    ),
)
def get_recipe(runtime: ToolRuntime[PlannerDeps], recipe_id: int) -> dict:
    def body(session: Session) -> dict:
        detail = recipe_detail(session, recipe_id)
        return {"error": "not_found"} if detail is None else detail

    return run_tool(runtime.context, body)


@tool(
    "compute_missing",
    args_schema=RecipeIdsArgs,
    description=(
        "For each existing recipe id, list the required ingredients that are not in stock. "
        "Optional ingredients are ignored. Ids that do not exist are listed in "
        "unknown_recipe_ids."
    ),
)
def compute_missing(runtime: ToolRuntime[PlannerDeps], recipe_ids: list[int]) -> dict:
    deps = runtime.context

    def body(session: Session) -> dict:
        ctx = load_planning_context(session, deps.constraints)
        known, unknown = _known_ids(session, recipe_ids)
        missing = stock_compute_missing(session, ctx, known)
        return {
            "missing": {
                str(recipe_id): [
                    {
                        "name": line.name,
                        "ingredient_id": line.ingredient_id,
                        "reason": line.reason,
                        "choice_group": line.choice_group,
                    }
                    for line in lines
                ]
                for recipe_id, lines in missing.items()
            },
            "unknown_recipe_ids": unknown,
        }

    return run_tool(deps, body)


@tool(
    "check_cookware",
    args_schema=RecipeIdsArgs,
    description=(
        "For each existing recipe id, list the cookware the household does not own. Ids that "
        "do not exist are listed in unknown_recipe_ids."
    ),
)
def check_cookware(runtime: ToolRuntime[PlannerDeps], recipe_ids: list[int]) -> dict:
    deps = runtime.context

    def body(session: Session) -> dict:
        ctx = load_planning_context(session, deps.constraints)
        known, unknown = _known_ids(session, recipe_ids)
        missing = missing_cookware(session, ctx, known)
        return {
            "missing_cookware": {
                str(recipe_id): [{"id": item_id, "name": name} for item_id, name in items]
                for recipe_id, items in missing.items()
            },
            "unknown_recipe_ids": unknown,
        }

    return run_tool(deps, body)


@tool(
    "get_preferences",
    description=(
        "The dietary limits of the selected diners for this meal, under anonymous codes "
        "such as Diner 1. Dishes they cannot eat are already excluded by code."
    ),
)
def get_preferences(runtime: ToolRuntime[PlannerDeps]) -> dict:
    deps = runtime.context

    def body(session: Session) -> dict:
        ctx = load_planning_context(session, deps.constraints)
        return {"preferences": meal_preferences(session, ctx, current_table())}

    return run_tool(deps, body)


@tool(
    "update_inventory",
    args_schema=UpdateInventoryArgs,
    description=(
        "Apply stock changes. Unknown names are returned in unmatched and never created; "
        "changes that do not fit the ingredient's stock mode are returned in rejected."
    ),
)
def update_inventory_tool(
    runtime: ToolRuntime[PlannerDeps], changes: list[InventoryChangeArg]
) -> dict:
    parsed = [
        InventoryChange(**(c.model_dump() if isinstance(c, BaseModel) else c)) for c in changes
    ]

    def body(session: Session) -> dict:
        result = update_inventory(session, parsed)
        session.commit()
        return result

    return run_tool(runtime.context, body)


PLANNER_TOOLS: list[BaseTool] = [
    get_inventory,
    search_recipes_tool,
    get_recipe,
    compute_missing,
    check_cookware,
    get_preferences,
]
INVENTORY_TOOLS: list[BaseTool] = [update_inventory_tool]


def tools_spec(tools: list[BaseTool], extra_schemas: Sequence[type[BaseModel]] = ()) -> list[Any]:
    """What tools_version hashes: each tool's name, description and model-facing argument
    schema, then each extra schema."""
    spec: list[Any] = [
        {
            "name": item.name,
            "description": item.description,
            "args": item.tool_call_schema.model_json_schema(),
        }
        for item in tools
    ]
    spec += [
        {"schema": schema.__name__, "json": schema.model_json_schema()} for schema in extra_schemas
    ]
    return spec


def tools_version(tools: list[BaseTool], extra_schemas: Sequence[type[BaseModel]] = ()) -> str:
    """The first 12 hex characters of SHA-256 over each tool's name, description, and
    model-facing argument schema, plus any extra model-facing schemas such as the planner's
    final-answer schema, so a changed tool or schema changes the version."""
    return spec_fingerprint(tools_spec(tools, extra_schemas))
