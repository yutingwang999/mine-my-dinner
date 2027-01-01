"""The favourites switch on the agent engine: the planner's opening (shortlist marks and the
summary line), the planner's own search, the run record and `make_plan`'s result. With the
switch off, and on the workflow, the opening is as before."""

import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import delete

from minemydinner.agent.graph import GraphDeps, build_graph, build_plan_flow
from minemydinner.agent.records import PlanningRecorder
from minemydinner.agent.request import MAIN_PROMPT_VERSION, set_request_style
from minemydinner.models import AppPreference, Rating
from tests.agentfakes import ScriptedChatModel, final_proposal, make_llm_client, tool_call
from tests.planningfakes import L, make_recipe, rollback_session_factory, rule, self_diner
from tests.recipefakes import seeded  # noqa: F401
from tests.recorded import runs_in_test
from tests.test_main_engine import env, make_plan_call, say, tool_results  # noqa: F401
from tests.test_planner_memory import planner_openings

MARK = "saved_plans_90d"


def rated(session, title, score=5, dish_type="meat dish", **kwargs):
    recipe = make_recipe(session, title, dish_type, **kwargs)
    session.add(Rating(recipe_id=recipe.id, score=score))
    session.flush()
    return recipe


def plan_args(**request) -> dict:
    return {
        "brief": "Dinner, as the user asked.",
        "request": {"dishes": 1, "soups": 0, "mode": "shopping", **request},
    }


def plan(env, ids, *, search=False, text="做我爱吃的", **request) -> dict:  # noqa: F811
    replies = [make_plan_call(plan_args(**request))]
    if search:
        replies.append(tool_call("search_recipes", {}))
    replies += [final_proposal(ids), AIMessage("ok")]
    return say(env, text, replies)


def result_of(out: dict) -> dict:
    return json.loads(tool_results(out, "make_plan")[-1].content)


def shortlist_of(opening: str) -> dict:
    return json.loads(opening.split("\n")[1])


def candidates(opening: str) -> list[dict]:
    return [c for group in shortlist_of(opening).values() for c in group["candidates"]]


def summary_lines(opening: str) -> list[str]:
    start = opening.index("Plan this meal.")
    return opening[start:].split("\n")


def first_opening(env) -> str:  # noqa: F811
    """The planner's opening; every planner call of the run sends the same one."""
    openings = planner_openings(env)
    assert openings and len(set(openings)) == 1
    return openings[0]


def planner_run(session):
    (run,) = [r for r in runs_in_test(session) if r.prompt_version != MAIN_PROMPT_VERSION]
    return run


def planner_search_hits(env) -> list[dict]:  # noqa: F811
    results = [
        json.loads(m.content)
        for batch in env.model.sent
        for m in batch
        if m.type == "tool" and m.name == "search_recipes"
    ]
    assert results, "the planner's search ran no tool call"
    return results[-1]["hits"]


def test_opening_marks_favourites(env, session):  # noqa: F811
    plain = make_recipe(session, "清炒土豆", "meat dish")
    first = rated(session, "红烧肉", 5)
    second = rated(session, "可乐鸡翅", 4)
    plan(env, [first.id, second.id], dishes=2, favourites="liked")
    opening = first_opening(env)
    meat = shortlist_of(opening)["meat dish"]["candidates"]
    assert [c["id"] for c in meat[:2]] == [first.id, second.id]
    assert [c["id"] for c in meat[2:]] == [plain.id]
    for candidate in meat[:2]:
        assert list(candidate)[-3:] == ["rating", "notes", MARK]
        assert candidate[MARK] == 0
    assert all(MARK not in c for c in candidates(opening) if c["id"] not in {first.id, second.id})
    assert f'"notes":[],"{MARK}":0}}' in opening
    lines = summary_lines(opening)
    at = lines.index(next(x for x in lines if x.startswith("Filled by default:")))
    assert lines[at + 1] == "The user asks for: dishes they like"


def test_summary_line_after_the_wish(env, session):  # noqa: F811
    dish = rated(session, "红烧肉", 5)
    plan(env, [dish.id], query="川菜", favourites="liked")
    lines = summary_lines(first_opening(env))
    at = lines.index("The user feels like: 川菜")
    assert lines[at + 1] == "The user asks for: dishes they like"


@pytest.mark.parametrize(
    ("value", "words"),
    [("often", "dishes they cook often"), ("both", "dishes they like or cook often")],
)
def test_summary_line_per_value(env, session, value, words):  # noqa: F811
    plain = make_recipe(session, "清炒土豆", "meat dish")
    plan(env, [plain.id], favourites=value)
    assert f"\nThe user asks for: {words}\n" in first_opening(env)


def test_switch_off_has_no_line_and_no_mark(env, session):  # noqa: F811
    dish = rated(session, "红烧肉", 5)
    out = plan(env, [dish.id], search=True)
    opening = first_opening(env)
    assert "The user asks for:" not in opening
    assert MARK not in opening
    assert all(MARK not in hit for hit in planner_search_hits(env))
    result = result_of(out)
    assert "favourites_left_out" not in result and "favourites_none" not in result


def six_liked_meat(session):
    return [rated(session, f"肉{i}", 5) for i in range(6)]


def test_over_cap_favourite_marked_in_shortlist(env, session):  # noqa: F811
    made = six_liked_meat(session)
    plan(env, [made[0].id], favourites="liked")
    meat = shortlist_of(first_opening(env))["meat dish"]["candidates"]
    assert [c["id"] for c in meat[:5]] == [r.id for r in made[:5]]
    (extra,) = [c for c in meat[5:] if c["id"] == made[5].id]
    assert extra[MARK] == 0


def test_missing_cookware_favourite_never_marked(env, session):  # noqa: F811
    wok = rated(session, "回锅肉", 5, cookware=["炒锅"])
    plain = make_recipe(session, "清炒土豆", "meat dish")
    plan(env, [plain.id], search=True, favourites="liked")
    meat = shortlist_of(first_opening(env))["meat dish"]["candidates"]
    (entry,) = [c for c in meat if c["id"] == wok.id]
    assert entry["missing_cookware"] == ["炒锅"] and MARK not in entry
    (hit,) = [h for h in planner_search_hits(env) if h["id"] == wok.id]
    assert MARK not in hit


def test_planner_search_marks_favourites(env, session):  # noqa: F811
    made = six_liked_meat(session)
    plain = make_recipe(session, "清炒土豆", "meat dish")
    plan(env, [made[0].id], search=True, favourites="liked")
    hits = {h["id"]: h for h in planner_search_hits(env)}
    for recipe in made:
        assert list(hits[recipe.id])[-1] == MARK and hits[recipe.id][MARK] == 0
    assert MARK not in hits[plain.id]


def test_planner_search_marks_count(env, session):  # noqa: F811
    from tests.test_favourites import saved_plan

    cooked = make_recipe(session, "土豆炖肉", "meat dish")
    saved_plan(session, 3, cooked)
    saved_plan(session, 5, cooked)
    plan(env, [cooked.id], search=True, favourites="often")
    (hit,) = [h for h in planner_search_hits(env) if h["id"] == cooked.id]
    assert hit[MARK] == 2
    (entry,) = [c for c in candidates(first_opening(env)) if c["id"] == cooked.id]
    assert entry[MARK] == 2


def test_favourites_event_recorded(env, session):  # noqa: F811
    made = six_liked_meat(session)
    slow = rated(session, "红烧排骨", 5, time_min=90, time_source="stated")
    plan(env, [made[0].id], favourites="liked", time_limit_min=30)
    run = planner_run(session)
    (event,) = [e for e in run.events if e["kind"] == "favourites"]
    assert event == {
        "kind": "favourites",
        "value": "liked",
        "added": [r.title for r in made[:5]],
        "left_out": [
            {"title": slow.title, "reason": "time_limit"},
            {"title": made[5].title, "reason": "over_cap"},
        ],
    }
    assert run.request["favourites"] == "liked"


def test_run_request_without_switch(env, session):  # noqa: F811
    plain = make_recipe(session, "清炒土豆", "meat dish")
    plan(env, [plain.id])
    assert "favourites" not in planner_run(session).request


def test_make_plan_reports_left_out(env, session):  # noqa: F811
    me = self_diner(session).id
    rule(session, me, "allergy", allergen="egg")
    made = six_liked_meat(session)
    egg = rated(session, "番茄炒蛋", 5, lines=[L("鸡蛋")])
    slow = rated(session, "红烧排骨", 5, time_min=90, time_source="stated")
    out = plan(env, [made[0].id], favourites="liked", time_limit_min=30)
    result = result_of(out)
    left = result["favourites_left_out"]
    assert [(e["title"], e["reason"]) for e in left] == [
        (egg.title, "rule"),
        (slow.title, "time_limit"),
    ]
    # The rule as the main search's `blocked` words it (`rule_text`: the allergen's name).
    assert left[0]["diners"] == [{"diner": "Diner 1", "rule": "egg"}]
    assert "diners" not in left[1]
    assert "favourites_none" not in result


def test_make_plan_reports_missing_cookware(env, session):  # noqa: F811
    wok = rated(session, "回锅肉", 5, cookware=["炒锅"])
    plain = make_recipe(session, "清炒土豆", "meat dish")
    result = result_of(plan(env, [plain.id], favourites="liked"))
    assert result["favourites_left_out"] == [{"title": wok.title, "reason": "cookware"}]


def test_retry_search_still_marks_favourites(env, session):  # noqa: F811
    dish = rated(session, "红烧肉", 5)
    replies = [
        make_plan_call(plan_args(favourites="liked")),
        # Not in the library: validation fails and the planner runs again.
        final_proposal([999999999]),
        tool_call("search_recipes", {}),
        final_proposal([dish.id]),
        AIMessage("ok"),
    ]
    say(env, "做我爱吃的", replies)
    # The search ran on the second attempt only, after the retry message: the outcome comes
    # from the state there, not from a new opening.
    (search_call,) = [
        b for b in env.model.sent if any(m.type == "tool" and m.name == "search_recipes" for m in b)
    ]
    assert any("failed these checks" in str(m.content) for m in search_call)
    (hit,) = [h for h in planner_search_hits(env) if h["id"] == dish.id]
    assert hit[MARK] == 0
    (event,) = [e for e in planner_run(session).events if e["kind"] == "favourites"]
    assert event["added"] == [dish.title]


def test_no_shortlist_no_favourites_fields(env, session):  # noqa: F811
    env.deps.use_shortlist = False
    dish = rated(session, "红烧肉", 5)
    out = plan(env, [dish.id], search=True, favourites="liked")
    result = result_of(out)
    assert result["status"] == "planned"
    assert "favourites_none" not in result and "favourites_left_out" not in result
    assert "\nThe user asks for: dishes they like\n" in first_opening(env)
    (hit,) = [h for h in planner_search_hits(env) if h["id"] == dish.id]
    assert hit[MARK] == 0


def test_make_plan_no_left_out_key_when_empty(env, session):  # noqa: F811
    dish = rated(session, "红烧肉", 5)
    result = result_of(plan(env, [dish.id], favourites="liked"))
    assert "favourites_left_out" not in result and "favourites_none" not in result


def test_no_favourites_found(env, session):  # noqa: F811
    plain = make_recipe(session, "清炒土豆", "meat dish")
    out = plan(env, [plain.id], favourites="liked")
    result = result_of(out)
    assert result["status"] == "planned"
    assert result["favourites_none"] is True
    assert "favourites_left_out" not in result
    assert "\nThe user asks for: dishes they like\n" in first_opening(env)


def test_stale_outcome_never_reaches_a_later_plan(env, session):  # noqa: F811
    me = self_diner(session).id
    rule(session, me, "allergy", allergen="egg")
    rated(session, "番茄炒蛋", 5, lines=[L("鸡蛋")])
    plain = make_recipe(session, "清炒土豆", "meat dish")
    first = result_of(plan(env, [plain.id], favourites="liked"))
    assert first["favourites_left_out"]
    second = result_of(plan(env, [plain.id], text="再来一份别的"))
    assert "favourites_left_out" not in second and "favourites_none" not in second


# ---- the workflow ignores the switch ----


def workflow_opening(tmp_path, session, parsed: dict, thread: str, dish_id: int) -> str:
    model = ScriptedChatModel(
        structured={
            "Intent": [{"intent": "plan"}],
            "FollowUpReading": [{"kind": "new_meal"}],
            "ParsedRequest": [parsed],
        },
        replies=[final_proposal([dish_id])],
    )
    factory = rollback_session_factory(session)
    client = make_llm_client(tmp_path, factory, model)
    deps = GraphDeps(factory, client, PlanningRecorder(factory))
    graph = build_graph(deps, InMemorySaver())
    config = {"configurable": {"thread_id": thread}}
    graph.invoke({"messages": [HumanMessage("one dish")], "locale": "en"}, config)
    (call,) = [b for b in model.sent if b and "PlanProposal" in b[0].content]
    return next(m.content for m in call if m.type == "human")


def flow_opening(
    tmp_path, session, request: dict, thread: str, dish_id: int
) -> tuple[str, dict]:
    """The plan flow on workflow deps (no memory in planning), with `request` as given."""
    model = ScriptedChatModel(structured={}, replies=[final_proposal([dish_id])])
    factory = rollback_session_factory(session)
    client = make_llm_client(tmp_path, factory, model)
    flow = build_plan_flow(GraphDeps(factory, client, PlanningRecorder(factory)))
    out = flow.invoke(
        {"messages": [HumanMessage("one dish")], "locale": "en", "request": request},
        {"configurable": {"thread_id": thread}},
    )
    (call,) = [b for b in model.sent if b and "PlanProposal" in b[0].content]
    return next(m.content for m in call if m.type == "human"), out


def _workflow_setup(session):
    session.execute(delete(AppPreference))
    session.flush()
    set_request_style(session, "plan_then_adjust")
    return rated(session, "红烧肉", 5)


def test_workflow_ignores_favourites(tmp_path, session, seeded):  # noqa: F811
    dish = _workflow_setup(session).id
    parsed = {"dishes": 1, "mode": "shopping"}
    off = workflow_opening(tmp_path, session, parsed, "wf-off", dish)
    on = workflow_opening(tmp_path, session, {**parsed, "favourites": "liked"}, "wf-on", dish)
    assert on == off
    request = {"dishes": 1, "soups": 0, "mode": "shopping"}
    flow_off, _ = flow_opening(tmp_path, session, request, "flow-off", dish)
    liked = {**request, "favourites": "liked"}
    flow_on, out = flow_opening(tmp_path, session, liked, "flow-on", dish)
    assert flow_on == flow_off
    assert MARK not in flow_on and "The user asks for:" not in flow_on
    assert out.get("favourites_outcome") is None


def test_make_plan_description_explains_favourites_fields():
    from minemydinner.agent.main.tools_plan import make_plan_tool

    assert "favourites_left_out" in make_plan_tool.description
    assert "favourites_none" in make_plan_tool.description
