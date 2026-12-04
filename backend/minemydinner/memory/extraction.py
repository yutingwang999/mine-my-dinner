"""The memory extraction call (spec 6.3): what the model is shown and what it returns.

Nothing here writes; `memory/apply.py` turns the returned items into decisions.
"""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.store.base import BaseStore
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.agent.edits import EditError, newest_reply_id
from minemydinner.llm.client import LLMClient, StructuredResult
from minemydinner.memory.store import TastePreference, list_taste_preferences
from minemydinner.models import DietaryRule, Diner, MealPlan, MealPlanItem, Recipe
from minemydinner.planning.fingerprint import schema_version

# A version any record has used is never edited; a change makes the next version.
MEMORY_PROMPT_VERSION = "memory_v2"
PROMPT_DIR = Path(__file__).resolve().parent / "prompts"

# The recent dishes are those of the last RECENT_PLANS saved plans within RECENT_DAYS days.
RECENT_PLANS = 3
RECENT_DAYS = 14
# The model also sees the conversation's last CONTEXT_TURNS exchanges before the message, to
# understand it ("太咸了" answering "这次的红烧肉觉得怎么样？"); each is cut to EARLIER_MAX_CHARS.
CONTEXT_TURNS = 3
EARLIER_MAX_CHARS = 200

# The allergens' Chinese names, as the UI shows them (frontend message files).
ALLERGEN_NAMES_ZH = {
    "crustaceans": "甲壳类",
    "shellfish": "贝类",
    "fish": "鱼类",
    "egg": "蛋",
    "milk": "奶",
    "peanut": "花生",
    "tree nut": "树坚果",
    "soy": "大豆",
    "wheat": "小麦",
    "sesame": "芝麻",
}

# How the context block names a rule type.
RULE_WORDS = {"allergy": "allergy", "dietary restriction": "restriction", "dislike": "dislike"}


def load_memory_prompt(version: str = MEMORY_PROMPT_VERSION) -> str:
    # The files end with one newline, which is not part of the prompt.
    text = (PROMPT_DIR / f"{version}.md").read_text(encoding="utf-8")
    return text.removesuffix("\n")


# ---- the schema ----


class RatingItem(BaseModel):
    type: Literal["rating"]
    dish: str = Field(
        description=(
            "The dish in the user's words; an empty string when the user names no dish "
            "(\"这个菜\", \"昨天那顿\")."
        )
    )
    recipe_id: int | None = Field(
        default=None, description="The recipe id, only when the dish is one of the listed dishes."
    )
    score: int = Field(ge=1, le=5, description="very bad 1, bad 2, so-so 3, good 4, very good 5.")


class NoteItem(BaseModel):
    type: Literal["note"]
    dish: str = Field(
        description=(
            "The dish in the user's words; an empty string when the user names no dish."
        )
    )
    recipe_id: int | None = Field(
        default=None, description="The recipe id, only when the dish is one of the listed dishes."
    )
    text: str = Field(
        min_length=1,
        max_length=200,
        description="Short advice for next time, in the user's language (\"咸了，减盐\").",
    )


class PreferenceItem(BaseModel):
    type: Literal["preference"]
    text: str = Field(
        min_length=1,
        max_length=80,
        description="The taste or tendency, short, in the user's words.",
    )
    action: Literal["add", "same", "replaces"] = Field(
        description=(
            "add for a new preference; same when it restates a listed one; replaces when it "
            "contradicts a listed one."
        )
    )
    target: str | None = Field(
        default=None, description="The key of the listed preference for same or replaces."
    )


class RuleItem(BaseModel):
    type: Literal["rule"]
    food: str = Field(min_length=1, max_length=40, description="The one food, as the user said it.")
    kind: Literal["allergy", "restriction", "dislike"] = Field(
        description="allergy; restriction for doesn't eat (不吃); dislike for doesn't like (不爱吃)."
    )


# A union tagged by `type`. Left as a plain union so the JSON schema is an `anyOf`, which the
# providers' strict structured output accepts (a pydantic discriminator emits `oneOf`); each
# item validates against the one member whose `type` literal it carries.
MemoryItem = RatingItem | NoteItem | PreferenceItem | RuleItem


class MemoryExtraction(BaseModel):
    items: list[MemoryItem] = Field(
        description="What the message tells about the user's own lasting taste; usually empty."
    )
    only_memory: bool = Field(
        default=False,
        description=(
            "true when the message only states things to remember and asks nothing of the "
            "current meal or a new one; false when it also asks for a change or a meal, and "
            "false when items is empty."
        ),
    )


MEMORY_SCHEMA_VERSION = schema_version(MemoryExtraction)


# ---- the context ----


class RecentDish(BaseModel):
    recipe_id: int
    title: str
    saved_on: date | None


class RuleView(BaseModel):
    """One of the user's own rules, with the name shown for it."""

    rule_type: str
    allergen: str | None
    ingredient_id: int | None
    text: str | None
    shown: str


class EarlierMessage(BaseModel):
    role: Literal["user", "assistant"]
    text: str


class MemoryContext(BaseModel):
    locale: str
    preferences: list[TastePreference]
    rules: list[RuleView]
    recent: list[RecentDish]
    conversation_dishes: list[RecentDish]
    # Oldest first; for understanding the message only, never extracted from.
    earlier: list[EarlierMessage] = Field(default_factory=list)


def allergen_name(allergen: str, locale: str) -> str:
    return ALLERGEN_NAMES_ZH[allergen] if locale == "zh" else allergen


def rule_view(rule: DietaryRule, locale: str) -> RuleView:
    if rule.allergen is not None:
        shown = allergen_name(rule.allergen, locale)
    elif rule.ingredient is not None:
        ingredient = rule.ingredient
        english = locale != "zh" and ingredient.name_en
        shown = ingredient.name_en if english else ingredient.name_zh
    else:
        shown = rule.text or ""
    return RuleView(
        rule_type=rule.rule_type,
        allergen=rule.allergen,
        ingredient_id=rule.ingredient_id,
        text=rule.text,
        shown=shown,
    )


def self_rules(session: Session) -> list[DietaryRule]:
    query = (
        select(DietaryRule)
        .join(Diner, Diner.id == DietaryRule.diner_id)
        .where(Diner.is_self.is_(True))
        .order_by(DietaryRule.id)
    )
    return list(session.scalars(query))


def recent_dishes(session: Session) -> list[RecentDish]:
    """The dishes of the last RECENT_PLANS saved plans within RECENT_DAYS days, newest plan
    first; a dish in several plans is listed once, at its newest plan."""
    since = datetime.now(UTC) - timedelta(days=RECENT_DAYS)
    plans = list(
        session.scalars(
            select(MealPlan)
            .where(MealPlan.confirmed_at >= since)
            .order_by(MealPlan.confirmed_at.desc(), MealPlan.id.desc())
            .limit(RECENT_PLANS)
        )
    )
    if not plans:
        return []
    order = {plan.id: index for index, plan in enumerate(plans)}
    saved_on = {plan.id: plan.confirmed_at.date() for plan in plans}
    rows = session.execute(
        select(MealPlanItem.plan_id, Recipe.id, Recipe.title)
        .join(Recipe, Recipe.id == MealPlanItem.recipe_id)
        .where(MealPlanItem.plan_id.in_(order))
        .order_by(MealPlanItem.id)
    ).all()
    dishes: list[RecentDish] = []
    seen: set[int] = set()
    for plan_id, recipe_id, title in sorted(rows, key=lambda row: order[row.plan_id]):
        if recipe_id in seen:
            continue
        seen.add(recipe_id)
        dishes.append(RecentDish(recipe_id=recipe_id, title=title, saved_on=saved_on[plan_id]))
    return dishes


def conversation_dishes(values: dict) -> list[RecentDish]:
    """The dishes of the conversation's newest card."""
    try:
        reply_id = newest_reply_id(values)
    except EditError:
        return []
    card = values["reply_plans"][reply_id]
    return [
        RecentDish(recipe_id=recipe["id"], title=recipe["title"], saved_on=None)
        for recipe in card.get("recipes") or []
    ]


def _cut(text: str) -> str:
    return text if len(text) <= EARLIER_MAX_CHARS else text[:EARLIER_MAX_CHARS] + "…"


def earlier_messages(values: dict) -> list[EarlierMessage]:
    """The last CONTEXT_TURNS exchanges (at most twice as many messages) of the thread,
    oldest first. `values` is the thread as it was before the message being extracted (the
    chat reads it before the run adds the message), so the message itself is not among them.
    Tool and system messages and empty replies are skipped; a reply with a plan card is shown
    as its dishes, in the card's order."""
    cards = values.get("reply_plans") or {}
    earlier: list[EarlierMessage] = []
    for message in values.get("messages") or []:
        if isinstance(message, AIMessage) and message.id in cards:
            titles = [recipe["title"] for recipe in cards[message.id].get("recipes") or []]
            earlier.append(EarlierMessage(role="assistant", text=f"[plan: {', '.join(titles)}]"))
            continue
        if not isinstance(message, HumanMessage | AIMessage):
            continue
        content = message.content
        if not isinstance(content, str) or not content.strip():
            continue
        role = "user" if isinstance(message, HumanMessage) else "assistant"
        earlier.append(EarlierMessage(role=role, text=_cut(content.strip())))
    return earlier[-2 * CONTEXT_TURNS :]


def load_memory_context(
    session: Session, store: BaseStore, values: dict, locale: str
) -> MemoryContext:
    return MemoryContext(
        locale=locale,
        preferences=list_taste_preferences(store),
        rules=[rule_view(rule, locale) for rule in self_rules(session)],
        recent=recent_dishes(session),
        conversation_dishes=conversation_dishes(values),
        earlier=earlier_messages(values),
    )


def _lines(items: list[str]) -> str:
    return "\n".join(items) if items else "(none)"


def context_block(context: MemoryContext) -> str:
    preferences = [f"- {item.key}: {item.text}" for item in context.preferences]
    rules = [f"- {RULE_WORDS.get(rule.rule_type, rule.rule_type)}: {rule.shown}"
             for rule in context.rules]
    recent = [
        f"- {dish.recipe_id}: {dish.title}"
        + (f" (saved {dish.saved_on.isoformat()})" if dish.saved_on else "")
        for dish in context.recent
    ]
    current = [f"- {dish.recipe_id}: {dish.title}" for dish in context.conversation_dishes]
    earlier = [f"- {message.role}: {message.text}" for message in context.earlier]
    return "\n\n".join(
        [
            f"Locale: {context.locale}",
            "The user's active preferences (key: text):\n" + _lines(preferences),
            "The user's rules:\n" + _lines(rules),
            "Dishes of the user's recent saved plans, newest first (recipe_id: title):\n"
            + _lines(recent),
            "Dishes of the plan in this conversation, in the order shown on the card "
            "(dish 1, dish 2, ...) (recipe_id: title):\n" + _lines(current),
            "Earlier in this conversation (for understanding only; do not extract from these):\n"
            + _lines(earlier),
        ]
    )


def extraction_input(context: MemoryContext, text: str) -> str:
    """The user-side text the extraction model is sent: the context block, then the message.
    The memory evaluation hashes the same string, so the two cannot drift."""
    return f"{context_block(context)}\n\nMessage: {text}"


def extract_memory(
    client: LLMClient, task: str, text: str, context: MemoryContext
) -> StructuredResult[MemoryExtraction]:
    messages = [
        SystemMessage(load_memory_prompt()),
        HumanMessage(extraction_input(context, text)),
    ]
    return client.invoke_structured(task, messages, MemoryExtraction)
