from datetime import UTC, datetime, timedelta

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from minemydinner.memory.extraction import (
    MEMORY_PROMPT_VERSION,
    MEMORY_SCHEMA_VERSION,
    RECENT_PLANS,
    MemoryContext,
    MemoryExtraction,
    RecentDish,
    extract_memory,
    load_memory_context,
    load_memory_prompt,
)
from minemydinner.memory.store import add_taste_preference
from minemydinner.models import MealPlan, MealPlanItem
from tests.agentfakes import ScriptedChatModel, make_llm_client
from tests.planningfakes import make_recipe, rollback_session_factory, rule, self_diner
from tests.recipefakes import seeded  # noqa: F401


def _saved_plan(session, recipes, days_ago: int) -> MealPlan:
    plan = MealPlan(
        thread_id="t",
        constraints={},
        confirmed_at=datetime.now(UTC) - timedelta(days=days_ago),
    )
    session.add(plan)
    session.flush()
    for recipe in recipes:
        session.add(MealPlanItem(plan_id=plan.id, recipe_id=recipe.id, recipe_title=recipe.title))
    session.flush()
    return plan


def test_context_lists_recent_dishes_newest_first(session, seeded, memory_store):
    old = make_recipe(session, "老菜")
    older = make_recipe(session, "清炒白菜")
    newer = make_recipe(session, "红烧肉", "meat dish")
    _saved_plan(session, [old], days_ago=20)
    _saved_plan(session, [older], days_ago=3)
    newest = _saved_plan(session, [newer], days_ago=1)
    card = {"recipes": [{"id": older.id, "title": older.title}]}
    values = {"messages": [HumanMessage("hi", id="h"), AIMessage("plan", id="r")],
              "reply_plans": {"r": card}}

    # Read the stored values, as production does, not the in-memory UTC datetimes.
    session.flush()
    session.expire_all()

    context = load_memory_context(session, memory_store, values, "zh")

    assert [dish.recipe_id for dish in context.recent] == [newer.id, older.id]
    session.refresh(newest)
    assert context.recent[0].saved_on == newest.confirmed_at.date()
    assert context.conversation_dishes == [RecentDish(recipe_id=older.id, title="清炒白菜",
                                                      saved_on=None)]
    assert context.locale == "zh"


def test_context_keeps_only_the_newest_three_plans(session, seeded, memory_store):
    dishes = [make_recipe(session, f"菜{number}") for number in range(4)]
    for days_ago, dish in zip((4, 3, 2, 1), dishes, strict=True):
        _saved_plan(session, [dish], days_ago=days_ago)

    context = load_memory_context(session, memory_store, {}, "zh")

    assert RECENT_PLANS == 3
    assert [dish.recipe_id for dish in context.recent] == [d.id for d in dishes[:0:-1]]


def test_context_has_preferences_and_self_rules(session, seeded, memory_store):
    me = self_diner(session)
    rule(session, me.id, "dislike", ingredient="香菜")
    rule(session, me.id, "allergy", allergen="peanut")
    add_taste_preference(memory_store, "不爱吃辣", None)

    context = load_memory_context(session, memory_store, {}, "zh")

    assert [p.text for p in context.preferences] == ["不爱吃辣"]
    assert sorted(view.shown for view in context.rules) == sorted(["香菜", "花生"])
    assert context.conversation_dishes == []


def test_extract_sends_context_and_message(tmp_path, session, seeded, memory_store):
    preference = add_taste_preference(memory_store, "不爱吃辣", None)
    context = MemoryContext(
        locale="zh",
        preferences=[preference],
        rules=[],
        recent=[RecentDish(recipe_id=41, title="红烧肉", saved_on=None)],
        conversation_dishes=[RecentDish(recipe_id=42, title="清炒白菜", saved_on=None)],
    )
    model = ScriptedChatModel(structured={"MemoryExtraction": [{"items": []}]})
    client = make_llm_client(tmp_path, rollback_session_factory(session), model)

    result = extract_memory(client, "memory", "红烧肉太咸了", context)

    assert result.parsed == MemoryExtraction(items=[])
    system, human = model.sent[-1]
    assert isinstance(system, SystemMessage)
    assert system.content == load_memory_prompt()
    assert preference.key in human.content
    assert "41" in human.content and "42" in human.content
    assert human.content.endswith("Message: 红烧肉太咸了")


def test_prompt_version_and_schema_version():
    assert MEMORY_PROMPT_VERSION == "memory_v1"
    assert len(MEMORY_SCHEMA_VERSION) == 12
    assert '"items": []' in load_memory_prompt()
