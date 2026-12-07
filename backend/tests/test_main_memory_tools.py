"""The main agent's memory tools (plan 2b spec "Tools"): one `MemoryWrite` row per turn, one
line per call in call order, the workflow's decisions, and lines that `memory/lines.py` can
undo and choose on."""

import json

from langchain_core.messages import AIMessage
from sqlalchemy import select

from minemydinner.agent.main.tools import ALL_TOOLS
from minemydinner.agent.main.tools_memory import (
    MEMORY_TOOL_NAMES,
    append_decision,
    turn_write,
)
from minemydinner.agent.request import MAIN_PROMPT_VERSION
from minemydinner.memory.lines import choose_line, undo_line
from minemydinner.memory.store import add_note, get_note, list_notes, list_taste_preferences
from minemydinner.models import DietaryRule, MemoryWrite, Rating
from tests.agentfakes import final_proposal
from tests.planningfakes import self_diner
from tests.planningfakes import rule as saved_rule
from tests.recipefakes import seeded  # noqa: F401
from tests.test_main_engine import call, calls, final, make_plan_call, say, tool_results
from tests.test_main_engine import env, meat, veg  # noqa: F401

THREAD = "main-1"


def rows(session) -> list[MemoryWrite]:
    session.expire_all()
    return list(
        session.scalars(
            select(MemoryWrite).where(MemoryWrite.thread_id == THREAD).order_by(MemoryWrite.id)
        )
    )


def lines(row: MemoryWrite) -> list[dict]:
    """The row's decisions without their call ids."""
    return [{k: v for k, v in d.items() if k != "call_id"} for d in row.decisions]


def result(out: dict, name: str, index: int = -1) -> dict:
    return json.loads(tool_results(out, name)[index].content)


def remember(env, text: str, *items: dict) -> dict:
    """One turn whose model message makes the given memory calls, then replies."""
    out = say(env, text, [calls(*items), AIMessage("Noted.")])
    final(out)
    return out


def plan_turn(env, *dishes) -> dict:
    request = {"dishes": len(dishes), "soups": 0}
    out = say(
        env,
        "dinner",
        [
            make_plan_call({"brief": "Dinner.", "request": request}),
            final_proposal([dish.id for dish in dishes]),
            AIMessage("Here is your dinner."),
        ],
    )
    assert [r["id"] for r in out["current_plan"]["recipes"]] == [d.id for d in dishes]
    return out


def test_memory_tools_are_on_the_agent():
    assert MEMORY_TOOL_NAMES <= {t.name for t in ALL_TOOLS}


def test_rating_writes_one_line(env, session, veg):
    out = remember(env, "白菜太难吃了", call("save_rating", {"recipe_id": veg.id, "score": 2}))
    (row,) = rows(session)
    line = {
        "kind": "rating",
        "state": "applied",
        "recipe_id": veg.id,
        "title": "清炒白菜",
        "score": 2,
        "previous": None,
    }
    assert lines(row) == [line]
    assert result(out, "save_rating") == {"line": line}
    assert (row.thread_id, row.user_index, row.message, row.locale) == (
        THREAD, 0, "白菜太难吃了", "en",
    )
    assert row.prompt_version == MAIN_PROMPT_VERSION
    assert row.model not in ("", "unknown")
    (entry,) = row.extraction
    assert entry["tool"] == "save_rating"
    assert entry["args"] == {"recipe_id": veg.id, "score": 2}
    assert entry["call_id"] == row.decisions[0]["call_id"]
    assert session.get(Rating, veg.id).score == 2


def test_two_calls_append_in_order(env, session, veg):
    note = {
        "recipe_id": veg.id,
        "text": "少放盐",
        "complaint": True,
        "action": "add",
        "target": None,
    }
    remember(
        env,
        "白菜太咸了，下次少放盐",
        call("save_rating", {"recipe_id": veg.id, "score": 2}),
        call("save_note", note),
    )
    (row,) = rows(session)
    assert [d["kind"] for d in row.decisions] == ["rating", "note"]
    assert [e["tool"] for e in row.extraction] == ["save_rating", "save_note"]
    assert row.decisions[1]["state"] == "applied"
    assert [n.text for n in list_notes(env.store, veg.id)] == ["少放盐"]
    # A later message of the turn goes after both.
    out = say(
        env,
        "白菜不错",
        [
            calls(call("save_rating", {"recipe_id": veg.id, "score": 4})),
            calls(call("save_rating", {"recipe_id": veg.id, "score": 5})),
            AIMessage("Ok."),
        ],
    )
    final(out)
    first, second = rows(session)
    assert first.id == row.id and second.user_index == 1
    assert [d["score"] for d in second.decisions] == [4, 5]
    assert second.decisions[1]["previous"] == 4


def test_note_same_and_replaces_by_label(env, session, veg):
    plan_turn(env, veg)
    old = add_note(env.store, veg.id, "少放盐", "chat", None, True)
    replaces = {
        "recipe_id": veg.id,
        "text": "盐可以多一点",
        "complaint": False,
        "action": "replaces",
        "target": "n1",
    }
    out = remember(env, "其实盐可以多一点", call("save_note", replaces))
    line = result(out, "save_note")["line"]
    assert (line["state"], line["action"], line["replaced_text"]) == (
        "applied", "replaces", "少放盐",
    )
    assert "note_key" not in line and "call_id" not in line
    assert get_note(env.store, veg.id, old.key).text == "盐可以多一点"
    same = {**replaces, "action": "same"}
    out = remember(env, "盐多一点就好", call("save_note", same))
    line = result(out, "save_note")["line"]
    assert (line["state"], line["action"], line["text"]) == ("known", "same", "盐可以多一点")
    assert len(list_notes(env.store, veg.id)) == 1
    # The replace is undone with the workflow's undo: the old text and marker come back.
    replaced_row = rows(session)[0]
    undo_line(session, env.store, replaced_row.id, 0)
    assert get_note(env.store, veg.id, old.key).text == "少放盐"


def test_note_target_of_another_dish_adds(env, session, veg, meat):
    plan_turn(env, veg, meat)
    veg_note = add_note(env.store, veg.id, "火大一点", "chat", None, False)
    meat_note = add_note(env.store, meat.id, "肉要炖久一点", "chat", None, False)
    # The listing is the plan's order: veg's note is n1, meat's n2.
    other = {
        "recipe_id": veg.id,
        "text": "少放油",
        "complaint": True,
        "action": "replaces",
        "target": "n2",
    }
    unknown = {**other, "text": "多放蒜", "action": "same", "target": "n9"}
    remember(env, "白菜少放油多放蒜", call("save_note", other), call("save_note", unknown))
    row = rows(session)[-1]
    assert [(d["action"], d["state"], d["text"]) for d in row.decisions] == [
        ("add", "applied", "少放油"),
        ("add", "applied", "多放蒜"),
    ]
    assert get_note(env.store, meat.id, meat_note.key).text == "肉要炖久一点"
    assert get_note(env.store, veg.id, veg_note.key).text == "火大一点"
    assert len(list_notes(env.store, veg.id)) == 3


def test_note_labels_are_those_before_the_message(env, session, veg):
    plan_turn(env, veg)
    add_note(env.store, veg.id, "火大一点", "chat", None, False)
    # An add and a replace of n1 in one message: the add (run first) does not shift the
    # label the replace names.
    add = {"recipe_id": veg.id, "text": "少放油", "complaint": True, "action": "add"}
    replace = {
        "recipe_id": veg.id,
        "text": "火小一点",
        "complaint": True,
        "action": "replaces",
        "target": "n1",
    }
    remember(env, "少放油，火小一点", call("save_note", add), call("save_note", replace))
    row = rows(session)[-1]
    assert [(d["action"], d.get("replaced_text")) for d in row.decisions] == [
        ("add", None),
        ("replaces", "火大一点"),
    ]


def test_rule_and_diet_word(env, session):
    out = remember(env, "我不爱吃香菜", call("save_rule", {"food": "香菜", "kind": "dislike"}))
    line = result(out, "save_rule")["line"]
    assert (line["kind"], line["state"], line["rule_type"]) == ("rule", "applied", "dislike")
    me = self_diner(session)
    session.expire_all()
    (saved,) = session.scalars(select(DietaryRule).where(DietaryRule.diner_id == me.id))
    assert saved.id == line["rule_id"]
    out = remember(env, "香菜真不爱吃", call("save_rule", {"food": "香菜", "kind": "dislike"}))
    assert result(out, "save_rule")["line"]["state"] == "known"
    out = remember(env, "我吃素食", call("save_rule", {"food": "素食", "kind": "restriction"}))
    assert result(out, "save_rule")["line"] == {"kind": "diet_word", "state": "hint", "food": "素食"}


def test_save_rule_refuses_allergy(env, session):
    out = remember(env, "我对花生过敏", call("save_rule", {"food": "花生", "kind": "allergy"}))
    (message,) = tool_results(out, "save_rule")
    assert message.status == "error"
    assert "use_offer_allergy" in message.content
    assert rows(session) == []
    assert list(session.scalars(select(DietaryRule).where(DietaryRule.allergen == "peanut"))) == []


def test_offer_allergy_offered_and_known(env, session):
    out = remember(env, "我对花生过敏", call("offer_allergy", {"food": "花生"}))
    line = result(out, "offer_allergy")["line"]
    assert (line["kind"], line["state"], line["target"], line["allergen"]) == (
        "allergy", "offered", "allergen", "peanut",
    )
    (row,) = rows(session)
    assert row.extraction[0]["args"] == {"food": "花生"}
    # Nothing is saved until the user confirms.
    assert list(session.scalars(select(DietaryRule))) == []
    me = self_diner(session)
    existing = saved_rule(session, me.id, "allergy", allergen="peanut")
    out = remember(env, "花生过敏哦", call("offer_allergy", {"food": "花生"}))
    line = result(out, "offer_allergy")["line"]
    assert (line["state"], line["existing_rule_id"]) == ("known", existing.id)


def test_preference_add_same_replaces(env, session):
    out = remember(env, "我爱吃辣", call("save_preference", {"text": "爱吃辣", "action": "add"}))
    added = result(out, "save_preference")["line"]
    assert (added["action"], added["state"]) == ("add", "applied")
    key = added["key"]
    same = {"text": "喜欢辣", "action": "same", "target": key}
    out = remember(env, "我真的爱吃辣", call("save_preference", same))
    line = result(out, "save_preference")["line"]
    assert (line["action"], line["key"], line["text"]) == ("same", key, "爱吃辣")
    replaces = {"text": "不太能吃辣了", "action": "replaces", "target": key}
    out = remember(env, "最近不太能吃辣了", call("save_preference", replaces))
    line = result(out, "save_preference")["line"]
    assert (line["action"], line["replaced_key"], line["replaced_text"]) == (
        "replaces", key, "爱吃辣",
    )
    assert [p.text for p in list_taste_preferences(env.store)] == ["不太能吃辣了"]


def test_ask_which_dish_choose_then_pick(env, session, veg, meat):
    plan_turn(env, veg)
    ask = {"kind": "rating", "dish": "那个菜", "candidates": [veg.id, meat.id], "score": 4}
    out = remember(env, "那个菜不错", call("ask_which_dish", ask))
    line = result(out, "ask_which_dish")["line"]
    assert (line["kind"], line["state"], line["dish"], line["score"]) == (
        "rating", "choose", "那个菜", 4,
    )
    assert [(c["recipe_id"], c["on_card"]) for c in line["candidates"]] == [
        (veg.id, True),
        (meat.id, False),
    ]
    assert session.get(Rating, meat.id) is None
    row = rows(session)[-1]
    choose_line(session, env.store, row.id, 0, meat.id)
    assert session.get(Rating, meat.id).score == 4
    assert rows(session)[-1].decisions[0]["state"] == "applied"


def test_ask_which_dish_note_not_found_and_too_few(env, session, veg, meat):
    note = {
        "kind": "note",
        "dish": "那个汤",
        "candidates": [veg.id, meat.id],
        "text": "少放盐",
        "complaint": True,
    }
    out = remember(env, "那个汤太咸", call("ask_which_dish", note))
    line = result(out, "ask_which_dish")["line"]
    assert (line["state"], line["text"], line["complaint"]) == ("choose", "少放盐", True)
    missing = {"kind": "rating", "dish": "佛跳墙", "candidates": [], "score": 5}
    out = remember(env, "佛跳墙很好吃", call("ask_which_dish", missing))
    assert result(out, "ask_which_dish")["line"] == {
        "kind": "rating", "state": "not_found", "dish": "佛跳墙",
    }
    one = {"kind": "rating", "dish": "白菜", "candidates": [veg.id], "score": 5}
    out = remember(env, "白菜很好吃", call("ask_which_dish", one))
    assert result(out, "ask_which_dish") == {"error": "too_few_candidates"}
    assert len(rows(session)) == 2
    # A rating without its score is refused by the schema.
    out = remember(env, "那个菜", call("ask_which_dish", {**one, "score": None}))
    assert tool_results(out, "ask_which_dish")[-1].status == "error"
    assert len(rows(session)) == 2


def test_unknown_recipe_is_refused(env, session, veg):
    out = remember(env, "好吃", call("save_rating", {"recipe_id": 99999, "score": 5}))
    assert result(out, "save_rating") == {"error": "not_in_library"}
    ask = {"kind": "rating", "dish": "x", "candidates": [veg.id, 99999], "score": 5}
    out = remember(env, "好吃", call("ask_which_dish", ask))
    assert result(out, "ask_which_dish") == {"error": "not_in_library"}
    assert rows(session) == []


def test_lines_undo(env, session, veg):
    note = {"recipe_id": veg.id, "text": "少放盐", "complaint": True, "action": "add"}
    remember(
        env,
        "白菜太咸，下次少放盐；我不吃香菜；我爱吃辣",
        call("save_rating", {"recipe_id": veg.id, "score": 2}),
        call("save_note", note),
        call("save_rule", {"food": "香菜", "kind": "restriction"}),
        call("save_preference", {"text": "爱吃辣", "action": "add"}),
    )
    (row,) = rows(session)
    assert [d["state"] for d in row.decisions] == ["applied"] * 4
    for index in range(4):
        undo_line(session, env.store, row.id, index)
    session.expire_all()
    assert [d["state"] for d in session.get(MemoryWrite, row.id).decisions] == ["undone"] * 4
    assert session.get(Rating, veg.id) is None
    assert list_notes(env.store, veg.id) == []
    assert list(session.scalars(select(DietaryRule))) == []
    assert list_taste_preferences(env.store) == []


def test_append_decision_is_idempotent(session):
    row = turn_write(session, THREAD, 0, "hi", "en", "test")
    assert turn_write(session, THREAD, 0, "hi", "en", "test").id == row.id
    first = append_decision(session, row, "c1", {"tool": "t", "args": {}}, {"kind": "x"})
    again = append_decision(session, row, "c1", {"tool": "t", "args": {}}, {"kind": "y"})
    assert first == again == {"kind": "x", "call_id": "c1"}
    assert row.decisions == [first]
    assert row.extraction == [{"call_id": "c1", "tool": "t", "args": {}}]
    # Call order wins over run order.
    order = ["c1", "c2", "c3"]
    append_decision(session, row, "c3", {"tool": "t", "args": {}}, {"kind": "c"}, order)
    append_decision(session, row, "c2", {"tool": "t", "args": {}}, {"kind": "b"}, order)
    assert [d["call_id"] for d in row.decisions] == ["c1", "c2", "c3"]
    assert [e["call_id"] for e in row.extraction] == ["c1", "c2", "c3"]


def test_results_never_carry_note_keys_or_call_ids(env, session, veg, meat):
    plan_turn(env, veg)
    add_note(env.store, veg.id, "火大一点", "chat", None, False)
    note = {"recipe_id": veg.id, "text": "少放盐", "complaint": True, "action": "add"}
    replace = {**note, "text": "火小一点", "action": "replaces", "target": "n1"}
    ask = {"kind": "note", "dish": "那个菜", "candidates": [veg.id, meat.id],
           "text": "少放油", "complaint": True}
    # The allergy goes in a second model message: one rule call per message runs.
    first = calls(
        call("save_rating", {"recipe_id": veg.id, "score": 2}),
        call("save_note", note),
        call("save_note", replace),
        call("save_rule", {"food": "香菜", "kind": "restriction"}),
        call("save_preference", {"text": "爱吃辣", "action": "add"}),
        call("ask_which_dish", ask),
    )
    out = say(
        env,
        "白菜太咸，火小一点；我不吃香菜；对花生过敏；爱吃辣",
        [first, calls(call("offer_allergy", {"food": "花生"})), AIMessage("Noted.")],
    )
    final(out)
    sent = [m for m in out["messages"] if m.name in MEMORY_TOOL_NAMES]
    assert sorted({m.name for m in sent}) == sorted(MEMORY_TOOL_NAMES)
    for message in sent:
        payload = json.loads(message.content)
        assert "line" in payload, payload
        assert not {"note_key", "call_id"} & set(payload["line"]), payload
    # The row keeps both: undo needs the note key, a rerun the call id.
    row = rows(session)[-1]
    assert all(line["call_id"] for line in row.decisions)
    assert all(line["note_key"] for line in row.decisions if line["kind"] == "note"
               and line["state"] == "applied")
