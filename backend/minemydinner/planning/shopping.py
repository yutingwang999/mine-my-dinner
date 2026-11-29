"""The shopping list, built in code from the plan's recipes. No model call.

Facts are true: an amount appears only when a recipe line states it, and a shortfall only
where amounts sum exactly (grams against grams, pieces against pieces).
"""

from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.constants import CATEGORIES
from minemydinner.extraction.normalize import match_ingredient
from minemydinner.models import Ingredient, Recipe, RecipeIngredient
from minemydinner.planning.context import PlanningContext
from minemydinner.planning.stock import _held, compute_missing

GROUP_ORDER = (*CATEGORIES, "unrecognized")


class ListPart(BaseModel):
    recipe_id: int
    title: str
    amount: float | None = None
    unit: str | None = None
    text: str | None = None
    # True when this part entered the shortfall sum (grams with grams, pieces with pieces).
    in_sum: bool = False


class Shortfall(BaseModel):
    amount: float
    unit: Literal["g", "piece"]
    have: float


class ListItem(BaseModel):
    key: str
    group: str
    names: list[str]
    parts: list[ListPart] = Field(default_factory=list)
    shortfall: Shortfall | None = None
    note: str | None = None
    added: bool = False
    edited: bool = False


class ServingsNote(BaseModel):
    recipe_id: int
    title: str
    servings: int
    headcount: int


class ShoppingDraft(BaseModel):
    items: list[ListItem] = Field(default_factory=list)
    removed_keys: list[str] = Field(default_factory=list)
    servings_notes: list[ServingsNote] = Field(default_factory=list)


def group_of(session: Session, name: str) -> str:
    entry = match_ingredient(session, name)
    if entry is None or entry.category not in CATEGORIES:
        return "other"
    return entry.category


def _line_key(line: RecipeIngredient) -> str:
    if line.ingredient_id is not None:
        return f"i:{line.ingredient_id}"
    return f"n:{line.name.strip().casefold()}"


def _part(line: RecipeIngredient, title: str) -> ListPart:
    part = ListPart(recipe_id=line.recipe_id, title=title)
    if line.amount_type in ("exact", "count"):
        part.amount = None if line.amount is None else float(line.amount)
        part.unit = line.unit
    elif line.amount_type in ("spoon", "vague"):
        part.text = line.raw
    return part


def _category(session: Session, line: RecipeIngredient, cache: dict[int, str]) -> str:
    if line.ingredient_id is None:
        return "unrecognized"
    if line.ingredient_id not in cache:
        entry = session.get(Ingredient, line.ingredient_id)
        category = entry.category if entry is not None else "other"
        cache[line.ingredient_id] = category if category in CATEGORIES else "other"
    return cache[line.ingredient_id]


def _plain_sums(ctx: PlanningContext, lines: list[RecipeIngredient]) -> dict[int, dict]:
    """Per stocked ingredient, the exact sum of its plain (not optional, not in a choice
    group) lines, as `sum_exact_amounts` does: grams with grams, pieces with pieces."""
    sums: dict[int, dict] = {}
    for line in lines:
        item = ctx.stock.get(line.ingredient_id) if line.ingredient_id else None
        if item is None or line.choice_group is not None or line.amount is None:
            continue
        if line.amount_type == "exact" and line.unit == "g":
            have, unit = item.grams, "g"
        elif line.amount_type == "count" and line.unit == "piece":
            have, unit = item.count, "piece"
        else:
            continue
        if have is None:
            continue
        entry = sums.setdefault(
            line.ingredient_id, {"unit": unit, "needed": 0.0, "have": float(have), "lines": set()}
        )
        if entry["unit"] != unit:
            continue
        entry["needed"] += float(line.amount)
        entry["lines"].add(line.id)
    return sums


def build_list(
    session: Session, ctx: PlanningContext, recipe_ids: list[int], headcount: int
) -> ShoppingDraft:
    wanted = list(dict.fromkeys(recipe_ids))
    found = {r.id: r for r in session.scalars(select(Recipe).where(Recipe.id.in_(wanted)))}
    recipes = [found[i] for i in wanted if i in found]
    ids = [r.id for r in recipes]
    titles = {r.id: r.title for r in recipes}

    missing = compute_missing(session, ctx, ids)
    missing_marks = {
        (m.recipe_id, m.name, m.ingredient_id, m.choice_group)
        for lines in missing.values()
        for m in lines
    }
    missing_ingredients = {
        m.ingredient_id
        for lines in missing.values()
        for m in lines
        if m.ingredient_id is not None
    }

    # Every non-optional line, in dish order then line order.
    lines = [
        line
        for recipe in recipes
        for line in sorted(recipe.ingredients, key=lambda row: row.id)
        if not line.optional
    ]

    # A shortfall is claimed only when no line of the ingredient is missing and the stock row
    # that is summed is itself what makes the ingredient available (not a child's row).
    shortfalls = {}
    for ingredient_id, entry in _plain_sums(ctx, lines).items():
        if entry["needed"] <= entry["have"] or ingredient_id in missing_ingredients:
            continue
        roles = {row.role for row in lines if row.ingredient_id == ingredient_id}
        if all(_held(ctx, ingredient_id, role) for role in roles):
            shortfalls[ingredient_id] = entry

    cache: dict[int, str] = {}
    items: dict[str, ListItem] = {}
    for line in lines:
        mark = (line.recipe_id, line.name, line.ingredient_id, line.choice_group)
        is_missing = mark in missing_marks
        short = shortfalls.get(line.ingredient_id) if line.ingredient_id else None
        if line.choice_group is not None and not is_missing:
            continue
        if not is_missing and short is None:
            continue
        if line.choice_group is not None:
            key = f"c:{line.recipe_id}:{line.choice_group}"
            if key in items:
                continue
            options = [
                row
                for row in lines
                if row.recipe_id == line.recipe_id and row.choice_group == line.choice_group
            ]
            items[key] = ListItem(
                key=key,
                group=_category(session, options[0], cache),
                names=list(dict.fromkeys(row.name for row in options)),
                parts=[_part(row, titles[row.recipe_id]) for row in options],
            )
            continue
        key = _line_key(line)
        if key in items:
            continue
        in_sum = short["lines"] if short is not None else set()
        parts = []
        for row in lines:
            if row.choice_group is None and _line_key(row) == key:
                part = _part(row, titles[row.recipe_id])
                part.in_sum = row.id in in_sum
                parts.append(part)
        items[key] = ListItem(
            key=key,
            group=_category(session, line, cache),
            names=[line.name],
            parts=parts,
            shortfall=None
            if short is None
            else Shortfall(
                amount=short["needed"] - short["have"], unit=short["unit"], have=short["have"]
            ),
        )

    ordered = sorted(items.values(), key=lambda i: GROUP_ORDER.index(i.group))
    notes = [
        ServingsNote(recipe_id=r.id, title=r.title, servings=r.servings, headcount=headcount)
        for r in recipes
        if r.servings is not None and r.servings != headcount
    ]
    return ShoppingDraft(items=ordered, removed_keys=[], servings_notes=notes)


def carry_over(old: ShoppingDraft, new: ShoppingDraft) -> ShoppingDraft:
    """Keep the user's work from the old draft on a freshly built one."""
    new_keys = {i.key for i in new.items}
    removed = [key for key in dict.fromkeys(old.removed_keys) if key in new_keys]
    old_by_key = {i.key: i for i in old.items}
    items: list[ListItem] = []
    for entry in new.items:
        if entry.key in removed:
            continue
        previous = old_by_key.get(entry.key)
        if previous is not None and previous.note is not None:
            entry = entry.model_copy(update={"note": previous.note, "edited": True})
        items.append(entry)
    items.extend(i for i in old.items if i.added and i.key not in new_keys)
    items.sort(key=lambda i: GROUP_ORDER.index(i.group) if i.group in GROUP_ORDER else len(GROUP_ORDER))
    return ShoppingDraft(items=items, removed_keys=removed, servings_notes=new.servings_notes)
