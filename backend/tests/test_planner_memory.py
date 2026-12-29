"""The planner's opening on the agent engine: the date, the taste preferences, the user's
words and the assistant's brief follow the request summary. The workflow's opening is
unchanged."""

import json
from dataclasses import replace
from datetime import date
from unittest.mock import patch

from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import delete

from minemydinner.agent.graph import GraphDeps, build_graph
from minemydinner.agent.main.tools_plan import make_plan_tool
from minemydinner.agent.planner import TOOLS_VERSION, build_planner
from minemydinner.agent.planner_memory import PREFERENCE_TEXT_MAX, memory_lines, newest_user_words
from minemydinner.agent.records import PlanningRecorder
from minemydinner.agent.request import (
    ACTION_MESSAGES,
    AGENT_PLANNER_PROMPT_VERSION,
    MAIN_PROMPT_VERSION,
    PROMPT_DIR,
    PROMPT_VERSION,
    REPLAN_MESSAGE,
    set_request_style,
)
from minemydinner.memory.store import add_note, add_taste_preference
from minemydinner.models import AppPreference, Diner, Rating
from langgraph.checkpoint.memory import InMemorySaver
from tests.agentfakes import ScriptedChatModel, final_proposal, make_llm_client, tool_call
from tests.planningfakes import rollback_session_factory
from tests.recipefakes import seeded  # noqa: F401
from tests.recorded import latest_run, runs_in_test
from tests.test_main_engine import (  # noqa: F401
    PLAN_ARGS,
    env,
    make_plan_call,
    say,
    veg,
)

TODAY = date(2026, 12, 24)
BRIEF = "The user usually likes light food, but asked for spicy today: follow today."
EXACT = (
    "Today: 2026-12-24 (Thursday)\n"
    "The user's taste preferences (soft, the user's own):\n"
    "- 喜欢清淡\n"
    'The user\'s words this turn: "今天想吃辣的"\n'
    f"The assistant's brief: {BRIEF}"
)


def test_memory_lines_exact():
    assert memory_lines(TODAY, ["喜欢清淡"], "今天想吃辣的", BRIEF) == EXACT
    assert memory_lines(TODAY, [], None, None) == (
        "Today: 2026-12-24 (Thursday)\n"
        "The user's taste preferences (soft, the user's own): none\n"
        "The user's words this turn: none\n"
        "The assistant's brief: none"
    )


def test_memory_lines_cut_preference():
    out = memory_lines(TODAY, ["喜" * 120], None, None).split("\n")
    (line,) = [x for x in out if x.startswith("- ")]
    assert len(line) <= PREFERENCE_TEXT_MAX
    assert PREFERENCE_TEXT_MAX == 80


def test_newest_user_words():
    messages = [HumanMessage("first"), AIMessage("ok"), HumanMessage("今天想吃辣的")]
    assert newest_user_words(messages) == "今天想吃辣的"
    for texts in ACTION_MESSAGES.values():
        for message in texts.values():
            assert newest_user_words([HumanMessage("x"), HumanMessage(message)]) is None
    assert newest_user_words([AIMessage("hi")]) is None


def test_newest_user_words_replan_text_is_fixed():
    for text in REPLAN_MESSAGE.values():
        messages = [HumanMessage("first"), AIMessage("ok"), HumanMessage(text)]
        assert newest_user_words(messages) is None
        assert newest_user_words([HumanMessage(f" {text}\n")]) is None


def planner_openings(env) -> list[str]:
    """The planner's first human message of each planner call (the main agent's system
    prompt starts with "# Role")."""
    return [
        next(m.content for m in batch if m.type == "human")
        for batch in env.model.sent
        if batch and not (batch[0].type == "system" and batch[0].content.startswith("# Role"))
        and any(m.type == "human" for m in batch)
    ]


def test_agent_opening_has_memory_lines(env, veg):  # noqa: F811
    add_taste_preference(env.store, "喜欢清淡", None)
    args = {"brief": BRIEF, "request": {"dishes": 1, "soups": 0}}
    with patch("minemydinner.agent.planner_memory.app_today", return_value=TODAY):
        say(env, "今天想吃辣的", [make_plan_call(args), final_proposal([veg.id]), AIMessage("ok")])
    (opening,) = planner_openings(env)
    assert opening.endswith(f"\n\n{EXACT}")
    shortlist = opening.index("{")
    summary = opening.index("Today:")
    assert shortlist < summary


def _seed_rated_noted_dish(env, veg) -> None:  # noqa: F811
    env.session.add(Rating(recipe_id=veg.id, score=4))
    env.session.flush()
    add_note(env.store, veg.id, "Too salty\nlast time", "chat", None, complaint=True)


def test_agent_opening_shortlist_carries_rating_and_notes(env, veg):  # noqa: F811
    _seed_rated_noted_dish(env, veg)
    args = {"brief": "One dish.", "request": {"dishes": 1, "soups": 0}}
    say(env, "一道菜", [make_plan_call(args), final_proposal([veg.id]), AIMessage("ok")])
    (opening,) = planner_openings(env)
    shortlist = json.loads(opening.split("\n")[1])
    (candidate,) = [
        c for group in shortlist.values() for c in group["candidates"] if c["id"] == veg.id
    ]
    assert candidate["rating"] == 4
    assert candidate["notes"] == [{"text": "Too salty last time", "complaint": True}]


def test_agent_planner_search_hits_carry_notes(env, veg):  # noqa: F811
    _seed_rated_noted_dish(env, veg)
    args = {"brief": "One dish.", "request": {"dishes": 1, "soups": 0}}
    say(
        env,
        "一道菜",
        [
            make_plan_call(args),
            tool_call("search_recipes", {}),
            final_proposal([veg.id]),
            AIMessage("ok"),
        ],
    )
    results = [
        json.loads(m.content)
        for batch in env.model.sent
        for m in batch
        if m.type == "tool" and m.name == "search_recipes"
    ]
    assert results, "the planner's search ran no tool call"
    (hit,) = [h for h in results[-1]["hits"] if h["id"] == veg.id]
    assert hit["rating"] == 4
    assert hit["notes"] == [{"text": "Too salty last time", "complaint": True}]


def test_button_plan_has_no_words(env, veg):  # noqa: F811
    args = {"brief": "One dish.", "request": {"dishes": 1, "soups": 0}}
    say(env, "今天想吃辣的", [make_plan_call(args), final_proposal([veg.id]), AIMessage("ok")])
    env.model.sent.clear()
    say(
        env,
        ACTION_MESSAGES["en"]["switch_to_shopping"],
        [final_proposal([veg.id]), AIMessage("ok")],
    )
    openings = planner_openings(env)
    assert openings, "the button turn ran no plan flow"
    assert "The user's words this turn: none" in openings[0]
    assert "The assistant's brief: none" in openings[0]


def test_workflow_opening_unchanged(tmp_path, session, seeded, veg):  # noqa: F811
    session.execute(delete(AppPreference))
    session.flush()
    set_request_style(session, "plan_then_adjust")
    model = ScriptedChatModel(
        structured={
            "Intent": [{"intent": "plan"}],
            "FollowUpReading": [{"kind": "new_meal"}],
            "ParsedRequest": [{"dishes": 1}],
        },
        replies=[final_proposal([veg.id])],
    )
    factory = rollback_session_factory(session)
    client = make_llm_client(tmp_path, factory, model)
    deps = GraphDeps(factory, client, PlanningRecorder(factory))
    graph = build_graph(deps, InMemorySaver())
    config = {"configurable": {"thread_id": "wf-1"}}
    graph.invoke({"messages": [HumanMessage("one dish")], "locale": "en"}, config)
    (call,) = [b for b in model.sent if b and "PlanProposal" in b[0].content]
    opening = next(m.content for m in call if m.type == "human")
    expected = (
        "Shortlist: candidates from the user's library for each dish type this meal needs, "
        "best first, as JSON keyed by dish type.\n"
        '{"meat dish":{"complete":true,"candidates":[]},"vegetable dish":{"complete":true,'
        f'"candidates":[{{"id":{veg.id},"title":"清炒白菜","time_min":null,"time_source":null,'
        '"servings":2,"missing":[],"missing_cookware":[],"uses_expiring":[],"dislikes":[]}]}}\n\n'
        "Plan this meal.\n"
        "Reply locale: en\n"
        "Mode: fridge_only\n"
        "Headcount: 1\n"
        "Dishes (meat plus vegetable): 1\n"
        "Split: none (any mix of meat and vegetable dishes)\n"
        "Soups: 0\n"
        "Staple foods: 0, desserts: 0, snacks: 0\n"
        "Every count is exact unless it says at least, at most, or a range.\n"
        "Time limit: none\n"
        "Filled by default: headcount, mode\n"
        "Diners' dietary limits:\n"
        "- none recorded"
    )
    assert opening == expected


def test_opening_memory_text_is_prepared(env, veg, session):  # noqa: F811
    friend = Diner(display_name="小王", is_self=False)
    session.add(friend)
    session.flush()
    add_taste_preference(env.store, "小王喜欢清淡", None)
    args = {"brief": "One dish.", "request": {"dishes": 1, "soups": 0}}
    say(env, "一道菜", [make_plan_call(args), final_proposal([veg.id]), AIMessage("ok")])
    (opening,) = planner_openings(env)
    assert "Diner 2喜欢清淡" in opening and "小王" not in opening


def test_agent_planner_loads_v7():
    deps = GraphDeps(None, None, None)
    with patch("minemydinner.agent.planner._build_agent") as build:
        build_planner(replace(deps, memory_in_planning=True))
        build_planner(deps)
    on, off = (call.args[1] for call in build.call_args_list)
    assert on == (PROMPT_DIR / "planner_v7.md").read_text(encoding="utf-8")
    assert off == (PROMPT_DIR / "planner_v5.md").read_text(encoding="utf-8")


def _workflow_plan(tmp_path, session, veg) -> list:  # noqa: F811
    session.execute(delete(AppPreference))
    session.flush()
    set_request_style(session, "plan_then_adjust")
    model = ScriptedChatModel(
        structured={
            "Intent": [{"intent": "plan"}],
            "FollowUpReading": [{"kind": "new_meal"}],
            "ParsedRequest": [{"dishes": 1}],
        },
        replies=[final_proposal([veg.id])],
    )
    factory = rollback_session_factory(session)
    client = make_llm_client(tmp_path, factory, model)
    deps = GraphDeps(factory, client, PlanningRecorder(factory))
    graph = build_graph(deps, InMemorySaver())
    config = {"configurable": {"thread_id": "wf-records"}}
    graph.invoke({"messages": [HumanMessage("one dish")], "locale": "en"}, config)
    return model.sent


def test_agent_plan_run_records_planner_v7(env, veg):  # noqa: F811
    args = {"brief": "One dish.", "request": {"dishes": 1, "soups": 0}}
    say(env, "一道菜", [make_plan_call(args), final_proposal([veg.id]), AIMessage("ok")])
    runs = [r for r in runs_in_test(env.session) if r.prompt_version != MAIN_PROMPT_VERSION]
    (run,) = runs
    assert run.prompt_version == AGENT_PLANNER_PROMPT_VERSION == "planner_v7"
    # Unchanged by this plan (the spec quotes the older 13717db45c8b of planner_v5's time).
    assert run.tools_version == TOOLS_VERSION == "879ee251b6eb"
    v7 = (PROMPT_DIR / "planner_v7.md").read_text(encoding="utf-8")
    systems = [b[0].content for b in env.model.sent if b and b[0].type == "system"]
    assert v7 in systems


def test_workflow_plan_run_records_prompt_version(tmp_path, session, seeded, veg):  # noqa: F811
    sent = _workflow_plan(tmp_path, session, veg)
    run = latest_run(session)
    assert run.prompt_version == PROMPT_VERSION and run.tools_version == TOOLS_VERSION
    v5 = (PROMPT_DIR / "planner_v5.md").read_text(encoding="utf-8")
    assert any(b and b[0].content == v5 for b in sent)


def test_make_plan_description_names_memory():
    assert (
        "The brief also says how this meal uses the user's memory (ratings, notes, "
        "preferences) when the user's words bear on it, for example when today's wish "
        "differs from a stored preference."
    ) in make_plan_tool.description
