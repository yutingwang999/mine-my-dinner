"""The chat engine switch: a thread keeps the engine it was created with (`CHAT_ENGINE`), and
the API streams, resumes, reloads and edits an agent thread through the main agent."""

from typing import Any

import pytest
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import delete

from minemydinner.agent.graph import GraphDeps, build_graph
from minemydinner.agent.records import PlanningRecorder
from minemydinner.agent.request import ACTION_MESSAGES, MAIN_PROMPT_VERSION, set_request_style
from minemydinner.api.chat import ChatRuntime, get_chat_runtime, thread_engine
from minemydinner.api.deps import get_store
from minemydinner.main import app
from minemydinner.memory.turns import InlineExecutor, MemoryTurns
from minemydinner.models import AppPreference
from minemydinner.settings import get_settings
from tests.agentfakes import ScriptedChatModel, final_proposal, make_llm_client, tool_call
from tests.planningfakes import L, make_recipe, rollback_session_factory, rule, self_diner, stock
from tests.recipefakes import seeded  # noqa: F401
from tests.recorded import runs_in_test
from tests.test_chat_api import names, new_thread, of, post_message, post_resume, sse
from tests.test_main_engine import call, calls, make_plan_call, meat, serialized, veg  # noqa: F401


class RecordingModel(ScriptedChatModel):
    """A scripted model that also records the schema of every structured call."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.schemas: list[str] = []

    def with_structured_output(self, schema: type, include_raw: bool = False):
        self.schemas.append(schema.__name__)
        return super().with_structured_output(schema, include_raw)


@pytest.fixture
def engine_setting(monkeypatch):
    """Switches `CHAT_ENGINE` in a test; the cached settings are cleared after it."""

    def switch(value: str) -> None:
        monkeypatch.setenv("CHAT_ENGINE", value)
        get_settings.cache_clear()

    yield switch
    get_settings.cache_clear()


def install(tmp_path, session, model: ScriptedChatModel) -> ChatRuntime:
    session.execute(delete(AppPreference))
    session.flush()
    set_request_style(session, "plan_then_adjust")
    plain = rollback_session_factory(session)
    # The model calls' log opens its own sessions (`begin`), so it gets the plain factory.
    llm = make_llm_client(tmp_path, plain, model)
    factory = serialized(plain)
    turns = MemoryTurns(InlineExecutor())
    deps = GraphDeps(factory, llm, PlanningRecorder(factory), memory_turns=turns)
    runtime = ChatRuntime(
        build_graph(deps, InMemorySaver()),
        PlanningRecorder(factory),
        memory_turns=turns,
        store=app.dependency_overrides[get_store](),
        client=llm,
        session_factory=factory,
        graph_deps=deps,
    )
    app.dependency_overrides[get_chat_runtime] = lambda: runtime
    return runtime


@pytest.fixture
def model() -> RecordingModel:
    # The memory extraction is scripted, so a job started by mistake would run.
    return RecordingModel(structured={"MemoryExtraction": [{"items": []}]})


@pytest.fixture
def runtime(client, tmp_path, session, seeded, model):  # noqa: F811
    return install(tmp_path, session, model)


@pytest.fixture
def agent_thread(runtime, client, engine_setting) -> str:
    engine_setting("agent")
    return new_thread(client)


def thread(client, tid: str) -> dict[str, Any]:
    response = client.get(f"/api/chat/threads/{tid}")
    assert response.status_code == 200, response.text
    return response.json()


def dish_ids(card: dict) -> list[int]:
    return [r["id"] for r in card["recipes"]]


def plan_turn(client, model, tid: str, dishes: list) -> list:
    """A whole-meal turn on an agent thread: `make_plan`, then the reply."""
    request = {"dishes": len(dishes), "soups": 0}
    model.replies = [
        make_plan_call({"brief": "Dinner for one.", "request": request}),
        final_proposal([d.id for d in dishes]),
        AIMessage("Here is your dinner."),
    ]
    return sse(post_message(client, tid, "dinner for me", "en"))


def test_new_thread_records_agent_engine(runtime, client, engine_setting):
    before = new_thread(client)
    engine_setting("agent")
    tid = new_thread(client)
    assert thread_engine(runtime.graph.checkpointer, tid) == "agent"
    assert thread_engine(runtime.graph.checkpointer, before) == "workflow"
    # An agent thread reads like any thread before its first message.
    shown = thread(client, tid)
    assert shown["items"] == [] and shown["pending"] is None


def test_agent_turn_streams_message_and_plan(client, model, agent_thread, veg):  # noqa: F811
    events = plan_turn(client, model, agent_thread, [veg])
    assert of(events, "message") == [{"role": "assistant", "text": "Here is your dinner."}]
    (plan,) = of(events, "plan")
    assert dish_ids(plan) == [veg.id]
    # The card follows its reply.
    assert names(events).index("plan") == names(events).index("message") + 1
    assert names(events)[-1] == "done"
    assert "memory" not in names(events) and "error" not in names(events)
    assert "MemoryExtraction" not in model.schemas
    steps = [data["step"] for data in of(events, "progress")]
    assert "context" in steps and "check" in steps
    # The reload shows the reply with the same id and its card; tool traffic is left out.
    items = thread(client, agent_thread)["items"]
    assert [item["type"] for item in items] == ["user", "assistant"]
    assert items[1]["id"] == plan["reply_id"]
    assert items[1]["text"] == "Here is your dinner."
    assert dish_ids(items[1]["plan"]) == [veg.id]


def test_agent_thread_reload_shows_pending_diner_card(
    client, session, model, agent_thread, veg  # noqa: F811
):
    me = self_diner(session)
    request = {
        "headcount": 2,
        "others_mentioned": True,
        "dishes": 1,
        "mode": "shopping",
        "guests": [{"name": "Alex", "allergens": ["peanut"]}],
    }
    model.replies = [
        make_plan_call({"brief": "Dinner with Alex.", "request": request}),
        final_proposal([veg.id]),
        AIMessage("Dinner for two."),
    ]
    events = sse(post_message(client, agent_thread, "me and Alex, who is allergic to peanuts"))
    (asked,) = of(events, "interrupt")
    assert asked["kind"] == "diners"
    assert "plan" not in names(events)
    shown = thread(client, agent_thread)
    assert shown["pending"]["kind"] == "diners"
    assert shown["editable"] is False
    # The diner card takes no conflict confirmation.
    response = post_resume(client, agent_thread, {"confirm": []})
    assert response.status_code == 422 and response.json()["code"] == "wrong_answer_type"
    answer = {
        "selected": [me.id],
        "guests": [{"name": "Alex", "rules": [{"rule_type": "allergy", "allergen": "peanut"}]}],
    }
    events = sse(post_resume(client, agent_thread, answer))
    assert of(events, "message") == [{"role": "assistant", "text": "Dinner for two."}]
    (plan,) = of(events, "plan")
    assert dish_ids(plan) == [veg.id]
    assert thread(client, agent_thread)["pending"] is None


def _confirmed_swap(veg, crab) -> dict:  # noqa: F811
    """The call that swaps the crab in for the cabbage after the user's confirmation."""
    args = {"replace": [{"out": veg.id, "in": crab.id}], "confirm": True}
    return call("change_plan", args)


def _ask_to_add_crab(client, session, model, tid: str, veg) -> tuple[Any, dict]:  # noqa: F811
    """A plan of the cabbage, then a turn that asks to swap it for a crab dish the user is
    allergic to (a swap stays within the one-dish target): the turn waits on the
    `confirm_conflicts` question."""
    rule(session, self_diner(session).id, "allergy", allergen="crustaceans")
    stock(session, "海米", level="plenty")
    crab = make_recipe(session, "葱姜炒河蟹", "meat dish", [L("海米")])
    plan_turn(client, model, tid, [veg])
    model.replies = [
        calls(_confirmed_swap(veg, crab)),
        AIMessage("Done."),
    ]
    events = sse(post_message(client, tid, "swap in the crab anyway", "en"))
    (asked,) = of(events, "interrupt")
    assert asked["kind"] == "confirm_conflicts"
    return crab, asked


def test_confirm_conflicts_resume_type_check(client, session, model, agent_thread, veg):  # noqa: F811
    _, asked = _ask_to_add_crab(client, session, model, agent_thread, veg)
    me = self_diner(session)
    for value in ({"selected": [me.id]}, "confirm", "yes"):
        response = post_resume(client, agent_thread, value)
        assert response.status_code == 422, value
        assert response.json()["code"] == "wrong_answer_type"
    assert thread(client, agent_thread)["pending"]["kind"] == "confirm_conflicts"


def test_confirm_conflicts_resume_confirm_and_decline(
    client, session, model, agent_thread, veg  # noqa: F811
):
    crab, asked = _ask_to_add_crab(client, session, model, agent_thread, veg)
    # Declined: the plan stays, and no card is shown.
    events = sse(post_resume(client, agent_thread, None))
    assert "plan" not in names(events) and "error" not in names(events)
    shown = thread(client, agent_thread)
    assert shown["pending"] is None
    assert dish_ids(shown["current_plan"]) == [veg.id]
    # Asked again and confirmed with the conflicts shown: the dish replaces the cabbage.
    model.replies = [
        calls(_confirmed_swap(veg, crab)),
        AIMessage("Added."),
    ]
    events = sse(post_message(client, agent_thread, "swap in the crab anyway", "en"))
    (asked,) = of(events, "interrupt")
    events = sse(post_resume(client, agent_thread, {"confirm": asked["conflicts"]}))
    (plan,) = of(events, "plan")
    assert dish_ids(plan) == [crab.id]
    assert dish_ids(thread(client, agent_thread)["current_plan"]) == [crab.id]


def test_hand_edit_on_agent_thread(client, model, agent_thread, veg, meat):  # noqa: F811
    events = plan_turn(client, model, agent_thread, [veg, meat])
    (plan,) = of(events, "plan")
    body = {
        "reply_id": plan["reply_id"],
        "card_version": plan["version"],
        "recipe_id": veg.id,
        "locale": "en",
    }
    response = client.post(f"/api/chat/threads/{agent_thread}/plan/remove", json=body)
    assert response.status_code == 200, response.text
    assert dish_ids(response.json()["plan"]) == [meat.id]
    shown = thread(client, agent_thread)
    assert shown["editable"] is True
    assert dish_ids(shown["current_plan"]) == [meat.id]
    # The next turn runs, and its context block lists the edited plan.
    model.replies = [AIMessage("Noted.")]
    events = sse(post_message(client, agent_thread, "thanks", "en"))
    assert of(events, "message") == [{"role": "assistant", "text": "Noted."}]
    (block,) = [
        m.content
        for m in model.sent[-1]
        if isinstance(m, SystemMessage) and "Current plan:" in m.content
    ]
    assert f"- {meat.id} " in block
    assert f"- {veg.id} " not in block


def test_agent_thread_button_message(client, model, runtime, agent_thread, veg):  # noqa: F811
    plan_turn(client, model, agent_thread, [veg])
    model.sent.clear()
    model.replies = [final_proposal([veg.id]), AIMessage("You may shop now.")]
    events = sse(post_message(client, agent_thread, ACTION_MESSAGES["en"]["switch_to_shopping"]))
    assert "error" not in names(events)
    assert of(events, "message") == [{"role": "assistant", "text": "You may shop now."}]
    (plan,) = of(events, "plan")
    assert plan["spec"]["mode"] == "shopping"
    assert dish_ids(plan) == [veg.id]
    values = runtime.main_graph.get_state({"configurable": {"thread_id": agent_thread}}).values
    assert values["request"]["mode"] == "shopping"
    # The planner's call and the reply's: no main-model call before the button ran.
    assert len(model.sent) == 2


@pytest.fixture
def workflow_model(veg) -> RecordingModel:  # noqa: F811
    return RecordingModel(
        replies=[tool_call("get_recipe", {"recipe_id": veg.id}), final_proposal([veg.id])],
        structured={
            "Intent": [{"intent": "plan"}],
            "FollowUpReading": [{"kind": "new_meal"}],
            "ParsedRequest": [{}],
            "MemoryExtraction": [{"items": []}],
        },
    )


def test_workflow_thread_unaffected(
    client, tmp_path, session, seeded, workflow_model, engine_setting, veg  # noqa: F811
):
    runtime = install(tmp_path, session, workflow_model)
    tid = new_thread(client)
    engine_setting("agent")
    events = sse(post_message(client, tid))
    assert "Intent" in workflow_model.schemas
    (plan,) = of(events, "plan")
    assert dish_ids(plan) == [veg.id]
    # The memory extraction runs beside a workflow thread's message.
    assert "MemoryExtraction" in workflow_model.schemas
    assert thread_engine(runtime.graph.checkpointer, tid) == "workflow"
    assert runtime.main_graph is None


def test_save_and_list_write_on_agent_thread(client, model, runtime, agent_thread, veg):  # noqa: F811
    events = plan_turn(client, model, agent_thread, [veg])
    (plan,) = of(events, "plan")
    body = {"reply_id": plan["reply_id"], "card_version": plan["version"], "locale": "en"}
    response = client.post(f"/api/chat/threads/{agent_thread}/plan/save", json=body)
    assert response.status_code == 200, response.text
    plan_id = response.json()["plan_id"]
    values = runtime.main_graph.get_state({"configurable": {"thread_id": agent_thread}}).values
    assert values["saved_plan_id"] == plan_id
    # Written as the agent's end-of-turn node, never as a workflow node.
    saved = runtime.graph.checkpointer.get_tuple({"configurable": {"thread_id": agent_thread}})
    assert "FinishTurnMiddleware.after_agent" in saved.checkpoint["versions_seen"]
    assert "present_plan" not in saved.checkpoint["versions_seen"]
    shown = thread(client, agent_thread)
    assert shown["saved_plan_id"] == plan_id
    (reply,) = [item for item in shown["items"] if item["type"] == "assistant"]
    assert reply["saved"] == {"plan_id": plan_id, "current": True, "list": True}
    # The thread stays an agent thread whose next step is the end.
    assert shown["editable"] is True
    assert thread_engine(runtime.graph.checkpointer, agent_thread) == "agent"
    # A list write of the saved plan.
    view = response.json()["list"]
    url = f"/api/chat/threads/{agent_thread}/shopping-lists/{plan_id}/confirm"
    body = {"items": view["items"], "removed_keys": [], "rev": view["rev"]}
    confirmed = client.post(url, json=body)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["rev"] > view["rev"]
    # The next turn runs on the saved thread.
    model.replies = [AIMessage("Enjoy.")]
    events = sse(post_message(client, agent_thread, "thanks", "en"))
    assert of(events, "message") == [{"role": "assistant", "text": "Enjoy."}]


def _ask_diner_card(client, session, model, tid: str, veg) -> dict:  # noqa: F811
    request = {"headcount": 2, "others_mentioned": True, "dishes": 1}
    model.replies = [make_plan_call({"brief": "Dinner with Alex.", "request": request})]
    events = sse(post_message(client, tid, "me and Alex", "en"))
    (asked,) = of(events, "interrupt")
    assert asked["kind"] == "diners"
    return asked


@pytest.mark.parametrize("question", ["diners", "confirm_conflicts"])
def test_new_message_while_agent_question_pending(
    question, client, session, model, agent_thread, veg  # noqa: F811
):
    """The user types instead of answering: the open tool call gets an answer in the model
    request (OpenAI-compatible APIs refuse a call without one), and the turn completes."""
    if question == "diners":
        _ask_diner_card(client, session, model, agent_thread, veg)
    else:
        _ask_to_add_crab(client, session, model, agent_thread, veg)
    model.sent.clear()
    model.replies = [AIMessage("OK.")]
    events = sse(post_message(client, agent_thread, "never mind, thanks", "en"))
    assert "error" not in names(events)
    assert of(events, "message") == [{"role": "assistant", "text": "OK."}]
    (sent,) = model.sent
    called = {c["id"] for m in sent if isinstance(m, AIMessage) for c in m.tool_calls}
    answered = {m.tool_call_id for m in sent if isinstance(m, ToolMessage)}
    assert called and called <= answered
    shown = thread(client, agent_thread)
    assert shown["pending"] is None
    # The interrupted turn's record is closed as failed; the new one passed.
    session.expire_all()
    turns = [r for r in runs_in_test(session) if r.prompt_version == MAIN_PROMPT_VERSION]
    assert [r.final_passed for r in turns][-2:] == [False, True]
    # The next turn runs too.
    model.replies = [AIMessage("Enjoy.")]
    events = sse(post_message(client, agent_thread, "thanks", "en"))
    assert of(events, "message") == [{"role": "assistant", "text": "Enjoy."}]


def test_typed_save_on_agent_thread_emits_saved(client, model, agent_thread, veg):  # noqa: F811
    events = plan_turn(client, model, agent_thread, [veg])
    (plan,) = of(events, "plan")
    model.replies = [calls(call("save_plan")), AIMessage("Saved.")]
    events = sse(post_message(client, agent_thread, "save it", "en"))
    shown = thread(client, agent_thread)
    plan_id = shown["saved_plan_id"]
    assert plan_id is not None
    # The workflow's typed-save event, so the card shows as saved without a reload.
    assert of(events, "saved") == [{"plan_id": plan_id}]
    assert "card_updated" not in names(events)
    assert names(events).index("saved") < names(events).index("message")
    (reply,) = [i for i in shown["items"] if i["type"] == "assistant" and i["plan"]]
    assert reply["id"] == plan["reply_id"]
    # Other tools' updates carry the thread's saved plan too: no save is reported for them.
    events = plan_turn(client, model, agent_thread, [veg])
    assert "saved" not in names(events) and "card_updated" not in names(events)


def test_typed_save_on_agent_thread_marks_new_conflict(
    client, session, model, agent_thread, veg  # noqa: F811
):
    events = plan_turn(client, model, agent_thread, [veg])
    (plan,) = of(events, "plan")
    rule(session, self_diner(session).id, "dietary restriction", ingredient="小白菜")
    model.replies = [calls(call("save_plan")), AIMessage("Not saved.")]
    events = sse(post_message(client, agent_thread, "save it", "en"))
    assert "saved" not in names(events)
    (updated,) = of(events, "card_updated")
    assert updated["reply_id"] == plan["reply_id"]
    (conflict,) = updated["edit"]["conflicts"]
    assert conflict["recipe_id"] == veg.id
    shown = thread(client, agent_thread)
    (reply,) = [i for i in shown["items"] if i["type"] == "assistant" and i["plan"]]
    assert reply["plan"]["edit"]["conflicts"] == updated["edit"]["conflicts"]


def rating_turn(client, model, tid: str, veg, text: str = "白菜太难吃了") -> list:  # noqa: F811
    model.replies = [
        calls(call("save_rating", {"recipe_id": veg.id, "score": 2})),
        AIMessage("Noted."),
    ]
    return sse(post_message(client, tid, text, "en"))


def test_agent_turn_streams_memory_item(client, model, agent_thread, veg):  # noqa: F811
    events = rating_turn(client, model, agent_thread, veg)
    (item,) = of(events, "memory")
    assert item["type"] == "memory" and item["user_index"] == 0
    (line,) = item["lines"]
    assert (line["kind"], line["state"], line["recipe_id"], line["score"]) == (
        "rating", "applied", veg.id, 2,
    )
    assert line["index"] == 0
    # After the run, before the stream ends; no extraction job ran.
    assert names(events)[-2:] == ["memory", "done"]
    assert "MemoryExtraction" not in model.schemas
    # The next message's row carries the next user index.
    events = rating_turn(client, model, agent_thread, veg, "还是不好吃")
    (second,) = of(events, "memory")
    assert second["user_index"] == 1 and second["write_id"] != item["write_id"]
    # A turn that wrote nothing streams no memory item.
    model.replies = [AIMessage("Hello.")]
    assert "memory" not in names(sse(post_message(client, agent_thread, "hi", "en")))


def test_agent_memory_item_on_reload(client, model, agent_thread, veg):  # noqa: F811
    first = of(rating_turn(client, model, agent_thread, veg), "memory")[0]
    model.replies = [AIMessage("Hello.")]
    sse(post_message(client, agent_thread, "hi", "en"))
    second = of(rating_turn(client, model, agent_thread, veg, "还是不好吃"), "memory")[0]
    items = thread(client, agent_thread)["items"]
    kinds = [item["type"] for item in items]
    assert kinds == ["user", "memory", "assistant", "user", "assistant", "user", "memory", "assistant"]
    # The reload carries the stream's items, each right after its own user message.
    assert items[1] == first and items[6] == second
    assert items[0]["text"] == "白菜太难吃了" and items[5]["text"] == "还是不好吃"


def test_memory_line_actions_on_agent_rows(client, session, model, agent_thread, veg, meat):  # noqa: F811
    model.replies = [
        calls(
            call("save_rating", {"recipe_id": veg.id, "score": 2}, "a"),
            call(
                "ask_which_dish",
                {"kind": "rating", "dish": "那个菜", "candidates": [veg.id, meat.id], "score": 4},
                "b",
            ),
            call("offer_allergy", {"food": "花生"}, "c"),
        ),
        AIMessage("Noted."),
    ]
    events = sse(post_message(client, agent_thread, "白菜难吃，那个菜不错，我对花生过敏", "en"))
    (item,) = of(events, "memory")
    assert [line["state"] for line in item["lines"]] == ["applied", "choose", "offered"]
    base = f"/api/memory/writes/{item['write_id']}/lines"
    undone = client.post(f"{base}/0/undo")
    assert undone.status_code == 200, undone.text
    assert undone.json()["lines"][0]["state"] == "undone"
    chosen = client.post(f"{base}/1/choose", json={"recipe_id": meat.id})
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["lines"][1]["state"] == "applied"
    confirmed = client.post(f"{base}/2/confirm", json={"accept": True})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["lines"][2]["state"] == "confirmed"
    # The reload shows the settled lines.
    (shown,) = [i for i in thread(client, agent_thread)["items"] if i["type"] == "memory"]
    assert [line["state"] for line in shown["lines"]] == ["undone", "applied", "confirmed"]


def test_workflow_stream_unchanged(
    client, tmp_path, session, seeded, workflow_model, engine_setting, veg  # noqa: F811
):
    workflow_model.structured["MemoryExtraction"] = [
        {"items": [{"type": "rating", "dish": "清炒白菜", "recipe_id": None, "score": 2}]}
    ]
    install(tmp_path, session, workflow_model)
    tid = new_thread(client)
    engine_setting("agent")
    events = sse(post_message(client, tid, "清炒白菜太难吃了", "zh"))
    (item,) = of(events, "memory")
    assert item["user_index"] == 0
    assert [line["kind"] for line in item["lines"]] == ["rating"]
    assert names(events).count("memory") == 1 and names(events)[-1] == "done"
