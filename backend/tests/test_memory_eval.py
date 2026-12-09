"""The memory extraction evaluation (T1.6 Task 7): scripted models only, no paid call."""

import json

import pytest
import yaml

from minemydinner.evaluation import memory as memory_eval
from minemydinner.evaluation.memory import (
    CONFLICT_TASK,
    EVAL_TASK,
    MATCH_TASK,
    InputError,
    average_runs,
    evaluate,
    load_cases,
    main,
    parse_cases,
    summarize_run,
    write_run,
)
from minemydinner.evaluation.planning import UnsafeDatabase
from minemydinner.memory.matching import dictionary_aliases
from minemydinner.settings import Settings
from tests.agentfakes import ScriptedChatModel, make_llm_client
from tests.planningfakes import rollback_session_factory
from tests.recipefakes import seeded  # noqa: F401

MAIN_URL = "postgresql+psycopg://u:p@localhost:1/minemydinner"
TEST_URL = "postgresql+psycopg://u:p@localhost:1/minemydinner_test"

LIBRARY = [
    {"recipe_id": 1, "title": "糖醋排骨"},
    {"recipe_id": 2, "title": "清蒸鲈鱼"},
    {"recipe_id": 3, "title": "辣子鸡"},
    {"recipe_id": 4, "title": "清炒西兰花"},
    {"recipe_id": 5, "title": "土豆炖牛肉"},
]


def case(**overrides):
    base = {"id": "c", "message": "m", "locale": "zh", "library": LIBRARY, "expect": []}
    return {**base, **overrides}


def cases(*items):
    return parse_cases({"cases": list(items)}, "test")[1]


def extraction(items, only_memory=False):
    return {"items": items, "only_memory": only_memory}


def run(tmp_path, session, case_list, structured, error=None):
    model = ScriptedChatModel(structured=structured, error=error)
    factory = rollback_session_factory(session)
    client = make_llm_client(tmp_path, factory, model)
    aliases = dictionary_aliases(session)
    runs = evaluate(client, factory, case_list, aliases, runs=1)
    return runs[0], model


def rating(dish, score, recipe_id=None):
    return {"type": "rating", "dish": dish, "recipe_id": recipe_id, "score": score}


def note(dish, text, recipe_id=None):
    return {"type": "note", "dish": dish, "recipe_id": recipe_id, "text": text,
            "complaint": False, "action": "add"}


# ---- scoring ----


def test_scores_precision_recall_per_type(tmp_path, session, seeded):
    listed = [{"recipe_id": 1, "title": "糖醋排骨", "saved_on": "2026-12-01"}]
    one = case(
        id="mixed",
        message="糖醋排骨太甜了，不好吃",
        recent=listed,
        expect=[
            {"type": "rating", "recipe_id": 1, "score": [1, 2]},
            {"type": "note", "recipe_id": 1, "means": "少放糖"},
        ],
    )
    two = case(
        id="rule",
        message="我不吃香菜",
        expect=[{"type": "rule", "food": "香菜", "kind": "restriction"}],
    )
    got = [
        # The rating and the note are right; an extra rule is wrong.
        extraction([rating("糖醋排骨", 2, 1), note("糖醋排骨", "减糖", 1),
                    {"type": "rule", "food": "糖", "kind": "dislike"}]),
        # The rule's kind is wrong.
        extraction([{"type": "rule", "food": "香菜", "kind": "dislike"}]),
    ]
    records, _ = run(tmp_path, session, cases(one, two), {"MemoryExtraction": got})

    summary = summarize_run(records)
    items = summary["items"]
    assert items["rating"] == {"expected": 1, "got": 1, "matched": 1, "precision": 1.0,
                               "recall": 1.0}
    assert items["note"]["precision"] == 1.0 and items["note"]["recall"] == 1.0
    assert items["rule"] == {"expected": 1, "got": 2, "matched": 0, "precision": 0.0,
                             "recall": 0.0}
    assert items["preference"]["precision"] is None
    assert summary["dish_resolution"] == {"judged": 2, "correct": 2, "accuracy": 1.0}
    # The note's text goes to the spot check with what it should mean.
    spot = records[0]["spot_check"]
    assert {"type": "note", "means": "少放糖", "text": "减糖", "recipe_id": 1} in spot
    assert all(r["task"] == EVAL_TASK for r in records[0]["calls"])


def test_score_range_match(tmp_path, session, seeded):
    listed = [{"recipe_id": 1, "title": "糖醋排骨", "saved_on": "2026-12-01"}]
    expect = [{"type": "rating", "recipe_id": 1, "score": [1, 2]}]
    inside = case(id="inside", recent=listed, expect=expect)
    outside = case(id="outside", recent=listed, expect=expect)
    got = [extraction([rating("糖醋排骨", 1, 1)]), extraction([rating("糖醋排骨", 3, 1)])]
    records, _ = run(tmp_path, session, cases(inside, outside), {"MemoryExtraction": got})

    assert [r["items_matched"] for r in records] == [1, 0]
    summary = summarize_run(records)
    assert summary["items"]["rating"]["matched"] == 1
    # The dish was right both times: only the score missed.
    assert summary["dish_resolution"]["accuracy"] == 1.0


def test_false_memory_rate_counts_empty_expect_cases(tmp_path, session, seeded):
    quiet = case(id="quiet", message="今晚吃什么？")
    thanks = case(id="thanks", message="谢谢")
    told = case(id="told", message="我不吃香菜",
                expect=[{"type": "rule", "food": "香菜", "kind": "restriction"}])
    got = [
        extraction([]),
        extraction([{"type": "preference", "text": "谢谢", "action": "add", "target": None}]),
        extraction([]),
    ]
    records, _ = run(tmp_path, session, cases(quiet, thanks, told), {"MemoryExtraction": got})

    assert summarize_run(records)["false_memory"] == {"cases": 2, "with_items": 1, "rate": 0.5}


def test_choose_expectation_matches_choose_resolution(tmp_path, session, seeded):
    card = [{"recipe_id": 1, "title": "糖醋排骨"}, {"recipe_id": 2, "title": "清蒸鲈鱼"}]
    ambiguous = case(
        id="which",
        message="这个菜一般般",
        card=card,
        expect=[{"type": "rating", "choose": [1, 2], "score": [2, 3]}],
    )
    unknown = case(
        id="unknown",
        message="酸菜鱼很难吃",
        expect=[{"type": "rating", "not_found": True, "score": [1, 2]}],
    )
    got = [extraction([rating("这个菜", 3)]), extraction([rating("酸菜鱼", 1)])]
    records, model = run(tmp_path, session, cases(ambiguous, unknown), {"MemoryExtraction": got})

    assert records[0]["got"][0]["resolution"] == {"kind": "choose", "candidates": [1, 2]}
    assert records[1]["got"][0]["resolution"] == {"kind": "none"}
    assert [r["items_matched"] for r in records] == [1, 1]
    # No candidate: not found without a matching call.
    assert all(r["task"] == EVAL_TASK for record in records for r in record["calls"])


def test_fuzzy_name_goes_through_the_matching_task(tmp_path, session, seeded):
    fuzzy = case(
        id="fuzzy",
        message="那个土豆牛肉很好吃",
        expect=[{"type": "rating", "recipe_id": 5, "score": [4, 5]}],
    )
    structured = {
        "MemoryExtraction": [extraction([rating("土豆牛肉", 4)], True)],
        "DishMatch": [{"recipe_id": 5, "sure": True}],
    }
    records, _ = run(tmp_path, session, cases(fuzzy), structured)

    record = records[0]
    assert record["got"][0]["resolution"] == {"kind": "one", "recipe_id": 5}
    assert record["items_matched"] == 1
    assert [call["task"] for call in record["calls"]] == [EVAL_TASK, MATCH_TASK]


def test_preference_action_after_code(tmp_path, session, seeded):
    saved = [{"key": "p1", "text": "不爱吃辣"}]
    restated = case(
        id="same",
        message="我不爱吃辣",
        preferences=saved,
        expect=[{"type": "preference", "action": "same", "target": "p1", "means": "不爱吃辣"}],
    )
    replaced = case(
        id="replaces",
        message="最近爱吃辣了",
        preferences=saved,
        expect=[{"type": "preference", "action": "replaces", "target": "p1",
                 "means": "爱吃辣"}],
    )
    got = [
        # An add whose text equals a saved one is a restatement after code.
        extraction([{"type": "preference", "text": "不爱吃辣", "action": "add", "target": None}]),
        # A replaces with an unknown key is an add after code.
        extraction([{"type": "preference", "text": "爱吃辣", "action": "replaces",
                     "target": "p9"}]),
    ]
    records, _ = run(tmp_path, session, cases(restated, replaced), {"MemoryExtraction": got})

    assert records[0]["got"][0]["action_after_code"] == "same"
    assert records[0]["got"][0]["target_after_code"] == "p1"
    assert records[1]["got"][0]["action_after_code"] == "add"
    summary = summarize_run(records)
    assert summary["preference_action"] == {"judged": 2, "correct": 1, "accuracy": 0.5}


# ---- the gate (addendum 1) ----


def test_gate_accuracy_and_false_gates(tmp_path, session, seeded):
    listed = [{"recipe_id": 1, "title": "糖醋排骨", "saved_on": "2026-12-01"}]
    only = case(id="only", recent=listed, only_memory=True,
                expect=[{"type": "note", "recipe_id": 1, "means": "少放糖"}])
    mixed = case(id="mixed", recent=listed, only_memory=False,
                 expect=[{"type": "note", "recipe_id": 1, "means": "少放糖"}])
    rule_only = case(id="rule", only_memory=True,
                     expect=[{"type": "rule", "food": "香菜", "kind": "restriction"}])
    unmarked = case(id="unmarked")
    got = [
        extraction([note("糖醋排骨", "减糖", 1)], True),
        # A meal request judged memory-only: a false gate.
        extraction([note("糖醋排骨", "减糖", 1)], True),
        # A rule is memory-only but never gated.
        extraction([{"type": "rule", "food": "香菜", "kind": "restriction"}], True),
        extraction([]),
    ]
    records, _ = run(
        tmp_path, session, cases(only, mixed, rule_only, unmarked), {"MemoryExtraction": got}
    )

    summary = summarize_run(records)
    assert summary["gate"] == {"cases": 3, "correct": 2, "accuracy": 2 / 3, "false_gates": 1,
                               "false_gate_cases": 1}
    # Two cases should not gate: the mixed one and the rule one.
    assert summary["would_gate"] == {"cases": 3, "correct": 2, "accuracy": 2 / 3,
                                     "false_gates": 1, "false_gate_cases": 2}
    assert records[2]["gate"] == {"expected": True, "got": True, "would_gate_expected": False,
                                  "would_gate": False}
    assert records[3]["gate"]["expected"] is None


# ---- conflicts (addendum 2) ----


CARD = [{"recipe_id": 3, "title": "辣子鸡"}, {"recipe_id": 4, "title": "清炒西兰花"}]


def test_conflicts_use_the_saved_text_of_a_restated_preference(tmp_path, session, seeded):
    restated = case(
        id="restated",
        message="我最近不太爱吃辣",
        preferences=[{"key": "p1", "text": "最近不太爱吃辣的"}],
        card=CARD,
        only_memory=True,
        expect=[{"type": "preference", "action": "same", "target": "p1", "means": "不爱吃辣"}],
        expect_conflicts=[3],
    )
    structured = {
        "MemoryExtraction": [extraction([{"type": "preference", "text": "最近不太爱吃辣",
                                          "action": "same", "target": "p1"}], True)],
        "PlanConflict": [{"recipe_ids": [3, 99]}],
    }
    records, model = run(tmp_path, session, cases(restated), structured)

    record = records[0]
    assert record["conflicts"]["got"] == [3]
    assert record["conflicts"]["texts"] == ["最近不太爱吃辣的"]
    assert record["conflicts"]["failed"] is False
    conflict_call = model.sent[-1][1].content
    assert "最近不太爱吃辣的" in conflict_call and "辣子鸡" in conflict_call
    # The card is the conversation's dishes too.
    assert "3: 辣子鸡" in model.sent[0][1].content
    assert [call["task"] for call in record["calls"]] == [EVAL_TASK, CONFLICT_TASK]
    summary = summarize_run(records)
    assert summary["conflicts"] == {
        "cases": 1, "exact": 1, "exact_rate": 1.0, "expected": 1, "got": 1, "matched": 1,
        "precision": 1.0, "recall": 1.0, "calls": 1, "failures": 0,
    }


def test_conflict_set_scoring_and_failures(tmp_path, session, seeded):
    spicy = case(
        id="spicy", card=CARD, expect_conflicts=[3],
        expect=[{"type": "preference", "action": "add", "means": "不爱吃辣"}],
    )
    none = case(
        id="none", card=CARD, expect_conflicts=[],
        expect=[{"type": "preference", "action": "add", "means": "喜欢清淡"}],
    )
    broken = case(
        id="broken", card=CARD, expect_conflicts=[3],
        expect=[{"type": "preference", "action": "add", "means": "不爱吃辣"}],
    )
    add = {"type": "preference", "text": "不爱吃辣", "action": "add", "target": None}
    structured = {
        "MemoryExtraction": [extraction([add], True)],
        # Too many on the first, one extra on the second, invalid output on the third.
        "PlanConflict": [{"recipe_ids": [3, 4]}, {"recipe_ids": [4]}, {"recipe_ids": "bad"}],
    }
    records, _ = run(tmp_path, session, cases(spicy, none, broken), structured)

    assert [r["conflicts"]["failed"] for r in records] == [False, False, True]
    summary = summarize_run(records)["conflicts"]
    assert summary["exact"] == 0 and summary["cases"] == 3
    assert (summary["expected"], summary["got"], summary["matched"]) == (2, 3, 1)
    assert summary["precision"] == 1 / 3 and summary["recall"] == 0.5
    assert (summary["calls"], summary["failures"]) == (3, 1)


# ---- runs, cost and failures ----


def test_failed_extraction_is_counted_and_scored_as_nothing(tmp_path, session, seeded):
    told = case(id="told", only_memory=True,
                expect=[{"type": "rule", "food": "香菜", "kind": "restriction"}])
    records, _ = run(tmp_path, session, cases(told), {}, error=RuntimeError("down"))

    assert records[0]["extraction_failed"] is True
    summary = summarize_run(records)
    assert summary["extraction_failures"] == 1
    assert summary["items"]["rule"]["recall"] == 0.0
    assert summary["gate"]["correct"] == 0


def test_cost_per_task_and_averages_over_runs(tmp_path, session, seeded):
    model = ScriptedChatModel(structured={"MemoryExtraction": [extraction([])]})
    factory = rollback_session_factory(session)
    client = make_llm_client(tmp_path, factory, model)
    runs = evaluate(client, factory, cases(case(id="a"), case(id="b")), {}, runs=2)

    assert len(runs) == 2 and all(len(records) == 2 for records in runs)
    summary = summarize_run(runs[0])
    cost = summary["cost_by_task"][EVAL_TASK]
    assert cost["calls"] == 2 and cost["input_tokens"] == 20 and cost["output_tokens"] == 10
    assert summary["per_message"]["calls"] == 1.0
    averaged = average_runs([summarize_run(records) for records in runs])
    assert averaged["false_memory"]["rate"] == 0.0
    assert averaged["cost_by_task"][EVAL_TASK]["calls"] == 2


def test_write_run_holds_summary_and_results(tmp_path):
    records = [{"case": "a", "run": 1, "message": "谢谢"}]
    folder = write_run(tmp_path, "20261204T000000Z-dev", {"run_id": "x"}, [records])

    assert json.loads((folder / "summary.json").read_text(encoding="utf-8")) == {"run_id": "x"}
    lines = (folder / "results.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[0])["message"] == "谢谢"


# ---- inputs and guards ----


def test_loader_names_the_bad_case(tmp_path):
    path = tmp_path / "cases.yaml"
    bad = case(id="bad_one", expect=[{"type": "rating", "recipe_id": 99, "score": [1, 2]}])
    path.write_text(yaml.safe_dump({"cases": [case(id="good"), bad]}, allow_unicode=True),
                    encoding="utf-8")
    with pytest.raises(InputError, match="bad_one"):
        load_cases(path)


@pytest.mark.parametrize(
    "bad",
    [
        {"expect": [{"type": "rating", "recipe_id": 1, "choose": [1, 2], "score": [1, 2]}]},
        {"expect": [{"type": "rating", "recipe_id": 1, "score": [4, 2]}]},
        {"expect": [{"type": "preference", "action": "same", "means": "x"}]},
        {"expect": [{"type": "rule", "food": "香菜", "kind": "hate"}]},
        {"expect_conflicts": [3]},
        {"card": CARD, "expect_conflicts": [5]},
        {"recent": [{"recipe_id": 1, "title": "别的菜", "saved_on": "2026-12-01"}]},
        {"locale": "fr"},
        {"surprise": True},
    ],
)
def test_loader_rejects_bad_cases(bad):
    with pytest.raises(InputError, match="case x"):
        parse_cases({"cases": [case(id="x", **bad)]}, "test")


def test_loader_rejects_duplicate_ids_and_reads_the_role():
    with pytest.raises(InputError, match="dup"):
        parse_cases({"cases": [case(id="dup"), case(id="dup")]}, "test")
    role, loaded = parse_cases({"role": "held-out", "cases": [case(id="a")]}, "test")
    assert role == "held-out" and loaded[0].id == "a"


def test_dev_set_loads_and_covers_the_spec():
    from minemydinner.evaluation.memory import DEV_CASES

    _, loaded = load_cases(DEV_CASES)
    assert 40 <= len(loaded) <= 90
    types = {item.type for c in loaded for item in c.expect}
    assert types == {"rating", "note", "preference", "rule"}
    assert sum(not c.expect for c in loaded) >= 8
    assert {c.locale for c in loaded} == {"zh", "en"}
    assert any(c.only_memory is False and c.expect for c in loaded)
    assert any(c.expect_conflicts for c in loaded)
    assert any(c.earlier for c in loaded)
    # memory_v3's cases: dated contexts, notes on listed dishes, and every note expectation.
    assert any(c.today for c in loaded) and any(c.notes for c in loaded)
    notes = [item for c in loaded for item in c.expect if item.type == "note"]
    assert {n.complaint for n in notes} >= {True, False}
    assert {n.action for n in notes} >= {"add", "same", "replaces"}


def test_refuses_non_test_database(monkeypatch, tmp_path):
    settings = Settings(_env_file=None, database_url=MAIN_URL, test_database_url=TEST_URL)
    monkeypatch.setattr(memory_eval, "get_settings", lambda: settings)
    monkeypatch.setattr(memory_eval, "ensure_clean_tree", lambda: None)

    def never(*_args, **_kwargs):
        raise AssertionError("no engine or model may be made")

    monkeypatch.setattr(memory_eval, "create_engine", never)
    path = tmp_path / "cases.yaml"
    path.write_text(yaml.safe_dump({"cases": [case(id="a")]}), encoding="utf-8")

    assert main(["--cases", str(path), "--results-dir", str(tmp_path)]) == 2
    with pytest.raises(UnsafeDatabase):
        memory_eval.check_test_database(settings)


# ---- fix round 1 ----


def test_not_offered_fails_a_choice_that_offers_the_wrong_dish(tmp_path, session, seeded):
    library = [
        {"recipe_id": 1, "title": "Egg Rolls"},
        {"recipe_id": 2, "title": "Egg Fried Rice"},
        {"recipe_id": 3, "title": "Steamed Egg Custard"},
    ]
    expect = [{"type": "note", "choose": [2, 3], "not_offered": [1], "means": "less salt"}]
    wrong = case(id="wrong", locale="en", library=library, expect=expect)
    # The same ids, but recipe 1 is no egg dish.
    right = case(id="right", locale="en", library=[
        {"recipe_id": 1, "title": "Lemon Chicken"}, *library[1:]], expect=expect)
    got = [extraction([note("egg", "less salt")])]
    records, _ = run(tmp_path, session, cases(wrong, right), {"MemoryExtraction": got})

    # "egg" is a whole word in all three titles: the egg rolls are offered too.
    resolution = records[0]["got"][0]["resolution"]
    assert resolution["kind"] == "choose" and sorted(resolution["candidates"]) == [1, 2, 3]
    assert [r["items_matched"] for r in records] == [0, 1]


def _find(titles, name):
    from minemydinner.evaluation.memory import Dish, case_library

    dishes = [Dish(recipe_id=number, title=title) for number, title in enumerate(titles, 1)]
    return case_library(dishes, {})(name)


def test_case_library_one_containing_title_is_a_candidate_not_single():
    found = _find(["鱼香肉丝", "清炒白菜"], "鱼")

    assert found.single is None
    assert [dish.recipe_id for dish in found.candidates] == [1]
    assert _find(["红烧肉", "红烧肉炖土豆"], "红烧肉").single.recipe_id == 1


def test_case_library_latin_name_matches_whole_words():
    found = _find(["Garlic Eggplant", "Scrambled Eggs", "Egg Fried Rice"], "egg")

    assert found.single is None
    assert {dish.recipe_id for dish in found.candidates} == {2, 3}


@pytest.mark.parametrize(
    "bad",
    [
        {"type": "note", "recipe_id": 1, "not_offered": [2], "means": "x"},
        {"type": "note", "choose": [1, 2], "not_offered": [2], "means": "x"},
        {"type": "note", "choose": [1, 2], "not_offered": [99], "means": "x"},
    ],
)
def test_not_offered_is_checked(bad):
    with pytest.raises(InputError, match="case x"):
        parse_cases({"cases": [case(id="x", expect=[bad])]}, "test")


class CapAfter:
    """A client whose calls after the first `allowed` hit the monthly cap."""

    def __init__(self, client, allowed):
        self.client, self.allowed = client, allowed

    def invoke_structured(self, task, messages, schema):
        from minemydinner.llm.client import MonthlyCapExceeded

        if self.allowed <= 0:
            raise MonthlyCapExceeded("cap")
        self.allowed -= 1
        return self.client.invoke_structured(task, messages, schema)

    def __getattr__(self, name):
        return getattr(self.client, name)


def test_monthly_cap_stops_the_run_and_keeps_what_completed(tmp_path, session, seeded):
    from minemydinner.evaluation.memory import EvaluationStopped

    model = ScriptedChatModel(structured={"MemoryExtraction": [extraction([])]})
    factory = rollback_session_factory(session)
    client = CapAfter(make_llm_client(tmp_path, factory, model), allowed=1)
    collected = []
    with pytest.raises(EvaluationStopped, match="monthly cap reached at case b of run 1"):
        evaluate(client, factory, cases(case(id="a"), case(id="b"), case(id="c")), {},
                 runs=2, collected=collected)

    assert [[r["case"] for r in records] for records in collected] == [["a"]]


def test_a_cap_hit_in_the_matcher_stops_the_run_too(tmp_path, session, seeded):
    from minemydinner.evaluation.memory import EvaluationStopped

    fuzzy = case(id="fuzzy", expect=[{"type": "rating", "recipe_id": 5, "score": [4, 5]}])
    model = ScriptedChatModel(
        structured={"MemoryExtraction": [extraction([rating("土豆牛肉", 4)], True)]}
    )
    factory = rollback_session_factory(session)
    client = CapAfter(make_llm_client(tmp_path, factory, model), allowed=1)
    collected = []
    with pytest.raises(EvaluationStopped, match="case fuzzy"):
        evaluate(client, factory, cases(fuzzy), dictionary_aliases(session),
                 collected=collected)
    assert collected == [[]]


def _main_with(monkeypatch, tmp_path, fake_evaluate):
    settings = Settings(_env_file=None, database_url=TEST_URL, test_database_url=TEST_URL)
    monkeypatch.setattr(memory_eval, "get_settings", lambda: settings)
    monkeypatch.setattr(memory_eval, "ensure_clean_tree", lambda: None)
    monkeypatch.setattr(memory_eval, "git_output", lambda *a: "abc\n")
    monkeypatch.setattr(
        memory_eval, "create_engine", lambda url: type("E", (), {"dispose": lambda s: None})()
    )
    monkeypatch.setattr(memory_eval, "sessionmaker", lambda **kw: None)
    monkeypatch.setattr(memory_eval, "check_empty", lambda factory: None)
    monkeypatch.setattr(memory_eval, "seed_dictionary", lambda factory: {})
    cleared = []
    monkeypatch.setattr(memory_eval, "clear_app_tables", lambda factory: cleared.append(1))
    monkeypatch.setattr(memory_eval, "evaluate", fake_evaluate)
    path = tmp_path / "cases_demo.yaml"
    path.write_text(yaml.safe_dump({"cases": [case(id="a"), case(id="b")]}), encoding="utf-8")
    code = main(["--cases", str(path), "--results-dir", str(tmp_path / "runs")])
    [folder] = (tmp_path / "runs").iterdir()
    summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    lines = (folder / "results.jsonl").read_text(encoding="utf-8").splitlines()
    return code, summary, lines, cleared


def _one_record(tmp_path, session):
    model = ScriptedChatModel(structured={"MemoryExtraction": [extraction([])]})
    factory = rollback_session_factory(session)
    client = make_llm_client(tmp_path, factory, model)
    return evaluate(client, factory, cases(case(id="a")), {})[0][0]


@pytest.mark.parametrize("stop", ["cap", "interrupt"])
def test_an_interrupted_run_saves_what_completed(monkeypatch, tmp_path, session, seeded, stop):
    from minemydinner.evaluation.memory import EvaluationStopped

    record = _one_record(tmp_path, session)

    def fake_evaluate(client, factory, cases_, aliases, runs, on_record=None, collected=None):
        collected.append([record])
        if stop == "cap":
            raise EvaluationStopped("monthly cap reached at case b of run 1")
        raise KeyboardInterrupt

    code, summary, lines, cleared = _main_with(monkeypatch, tmp_path, fake_evaluate)

    assert code == 1 and cleared == [1]
    assert summary["complete"] is False
    expected = ("monthly cap reached at case b of run 1" if stop == "cap"
                else "interrupted (KeyboardInterrupt)")
    assert summary["stop_reason"] == expected
    assert summary["cases_done"] == [1] and summary["runs"][0]["cases"] == 1
    assert [json.loads(line)["case"] for line in lines] == ["a"]


def test_a_complete_run_says_so(monkeypatch, tmp_path, session, seeded):
    record = _one_record(tmp_path, session)

    def fake_evaluate(client, factory, cases_, aliases, runs, on_record=None, collected=None):
        collected.append([record, {**record, "case": "b"}])
        return collected

    code, summary, lines, _ = _main_with(monkeypatch, tmp_path, fake_evaluate)
    assert code == 0 and summary["complete"] is True and summary["stop_reason"] is None
    assert summary["conditions"]["git_commit"] == "abc"
    assert len(lines) == 2


# ---- fix round 2: per-case results in summary.json, prompt file hashes ----


def test_case_failure_categories(tmp_path, session, seeded):
    listed = [{"recipe_id": 1, "title": "糖醋排骨", "saved_on": "2026-12-01"}]
    saved = [{"key": "p1", "text": "不爱吃辣"}, {"key": "p2", "text": "不爱吃甜"}]
    rule = {"type": "rule", "food": "香菜", "kind": "restriction"}
    pref_add = {"type": "preference", "text": "喜欢酸", "action": "add", "target": None}
    items = [
        case(id="score", recent=listed, expect=[{"type": "rating", "recipe_id": 1,
                                                 "score": [1, 2]}]),
        case(id="dish", recent=listed, expect=[{"type": "note", "recipe_id": 2, "means": "x"}]),
        case(id="missing", expect=[rule]),
        case(id="false", only_memory=False),
        case(id="kind", expect=[rule]),
        case(id="target", preferences=saved,
             expect=[{"type": "preference", "action": "same", "target": "p1", "means": "x"}]),
        case(id="ok", only_memory=True, expect=[rule]),
    ]
    got = [
        extraction([rating("糖醋排骨", 4, 1)]),
        extraction([note("糖醋排骨", "x", 1)]),
        extraction([pref_add]),
        extraction([pref_add], True),
        extraction([{**rule, "kind": "dislike"}]),
        extraction([{"type": "preference", "text": "我还是不爱吃甜", "action": "same",
                     "target": "p2"}]),
        extraction([rule], True),
    ]
    records, _ = run(tmp_path, session, cases(*items), {"MemoryExtraction": got})

    assert {r["case"]: r["failures"] for r in records} == {
        "score": ["score_out_of_range"],
        "dish": ["wrong_dish:note"],
        "missing": ["extra_item:preference", "missing_item:rule"],
        "false": ["false_memory", "false_gate"],
        "kind": ["wrong_rule_kind"],
        "target": ["wrong_preference_target"],
        "ok": [],
    }
    assert [r["passed"] for r in records] == [False] * 6 + [True]


def test_conflict_and_extraction_failures_are_named(tmp_path, session, seeded):
    add = {"type": "preference", "text": "不爱吃辣", "action": "add", "target": None}
    expect = [{"type": "preference", "action": "add", "means": "不爱吃辣"}]
    broken = case(id="broken", card=CARD, expect_conflicts=[3], expect=expect)
    structured = {"MemoryExtraction": [extraction([add])], "PlanConflict": [{"recipe_ids": "x"}]}
    records, _ = run(tmp_path, session, cases(broken), structured)
    assert records[0]["failures"] == ["conflict_call_failed", "conflict_ids_wrong"]

    told = case(id="told", only_memory=True,
                expect=[{"type": "rule", "food": "香菜", "kind": "restriction"}])
    records, _ = run(tmp_path, session, cases(told), {}, error=RuntimeError("down"))
    assert records[0]["failures"] == ["extraction_failed", "missing_item:rule",
                                      "only_memory_wrong"]


def test_summary_lists_cases_without_any_text(tmp_path, session, seeded):
    from datetime import UTC, datetime

    from minemydinner.evaluation.memory import prompt_files, save_run

    listed = [{"recipe_id": 1, "title": "糖醋排骨", "saved_on": "2026-12-01"}]
    one = case(id="secret_case", message="独一无二的消息甲乙丙", recent=listed,
               expect=[{"type": "note", "recipe_id": 1, "means": "期望的含义丁戊"}])
    two = case(id="quiet_case", message="另一条消息庚辛")
    got = [extraction([note("糖醋排骨", "模型写的笔记己", 1)]),
           extraction([{"type": "preference", "text": "模型写的偏好壬", "action": "add",
                        "target": None}])]
    records, _ = run(tmp_path, session, cases(one, two), {"MemoryExtraction": got})
    conditions = {"prompt_files": prompt_files()}

    folder, _, _ = save_run(tmp_path, tmp_path / "cases_demo.yaml",
                            datetime(2026, 12, 4, tzinfo=UTC), conditions, [records], None,
                            stopped_case=("third_case", 1))

    text = (folder / "summary.json").read_text(encoding="utf-8")
    for secret in ("独一无二的消息甲乙丙", "另一条消息庚辛", "模型写的笔记己", "模型写的偏好壬",
                   "期望的含义丁戊", "糖醋排骨"):
        assert secret not in text
    summary = json.loads(text)
    entries = {entry["id"]: entry for entry in summary["cases"]}
    assert list(entries) == ["secret_case", "quiet_case", "third_case"]
    first = entries["secret_case"]["runs"][0]
    assert first["passed"] is True and first["failures"] == [] and first["run"] == 1
    assert first["calls"] == 1 and first["model_time_ms"] >= 0 and "cost_usd" in first
    assert entries["quiet_case"]["runs"][0]["failures"] == ["false_memory"]
    assert entries["quiet_case"]["passed_runs"] == "0/1"
    assert entries["third_case"]["runs"] == [
        {"run": 1, "passed": False, "failures": ["stopped"], "calls": None, "cost_usd": None,
         "model_time_ms": None, "wall_ms": None}
    ]
    # The texts stay in results.jsonl.
    assert "模型写的笔记己" in (folder / "results.jsonl").read_text(encoding="utf-8")


def test_prompt_files_hash_the_three_prompts():
    import hashlib

    from minemydinner.evaluation.memory import prompt_files
    from minemydinner.memory.extraction import MEMORY_PROMPT_VERSION, PROMPT_DIR

    files = prompt_files()
    assert set(files) == {f"{MEMORY_PROMPT_VERSION}.md", "match_v1.md", "conflict_v1.md"}
    expected = hashlib.sha256((PROMPT_DIR / "conflict_v1.md").read_bytes()).hexdigest()
    assert files["conflict_v1.md"] == expected


def test_main_records_prompt_files_and_cases(monkeypatch, tmp_path, session, seeded):
    record = _one_record(tmp_path, session)

    def fake_evaluate(client, factory, cases_, aliases, runs, on_record=None, collected=None):
        collected.append([record])
        return collected

    _, summary, _, _ = _main_with(monkeypatch, tmp_path, fake_evaluate)
    assert set(summary["conditions"]["prompt_files"]) == {"memory_v3.md", "match_v1.md",
                                                         "conflict_v1.md"}
    assert summary["cases"][0]["id"] == "a"


def test_clean_tree_check_ignores_the_run_folders(monkeypatch):
    from minemydinner.evaluation import planning
    from minemydinner.evaluation.planning import UnsafeWorkingTree

    status = ("?? backend/eval_data/memory/runs/20261204T000000Z-dev/summary.json\n"
              "?? backend/eval_data/planning/runs/x/summary.json\n")
    monkeypatch.setattr(planning, "git_output", lambda *a: status)
    memory_eval.ensure_clean_tree()
    # The planning evaluation's own check still counts the memory run folders.
    with pytest.raises(UnsafeWorkingTree):
        planning.ensure_clean_tree()
    monkeypatch.setattr(planning, "git_output", lambda *a: status + " M backend/x.py\n")
    with pytest.raises(UnsafeWorkingTree):
        memory_eval.ensure_clean_tree()
    monkeypatch.setattr(planning, "git_output", lambda *a: None)
    with pytest.raises(UnsafeWorkingTree):
        memory_eval.ensure_clean_tree()


def test_an_untracked_planning_schema_archive_does_not_block_a_memory_run(monkeypatch):
    from minemydinner.evaluation import planning
    from minemydinner.evaluation.planning import UnsafeWorkingTree

    archive = "?? backend/eval_data/planning/schemas/memory_extraction_0123456789ab.json\n"
    monkeypatch.setattr(planning, "git_output", lambda *a: archive)
    memory_eval.ensure_clean_tree()
    # A changed tracked archive file still blocks it, as it blocks a planning run.
    changed = " M backend/eval_data/planning/schemas/memory_extraction_0123456789ab.json\n"
    monkeypatch.setattr(planning, "git_output", lambda *a: changed)
    with pytest.raises(UnsafeWorkingTree):
        memory_eval.ensure_clean_tree()


# ---- optional expectations ----


def test_optional_items(tmp_path, session, seeded):
    listed = [{"recipe_id": 1, "title": "糖醋排骨", "saved_on": "2026-12-01"}]
    expect = [
        {"type": "note", "recipe_id": 1, "means": "少炒一会儿"},
        {"type": "rating", "recipe_id": 1, "score": [1, 2], "optional": True},
    ]
    present = case(id="present", recent=listed, expect=expect)
    absent = case(id="absent", recent=listed, expect=expect)
    wrong = case(id="wrong", recent=listed, expect=expect)
    got = [
        extraction([note("糖醋排骨", "少炒", 1), rating("糖醋排骨", 2, 1)]),
        extraction([note("糖醋排骨", "少炒", 1)]),
        # A rating that misses the optional one's range is an extra item.
        extraction([note("糖醋排骨", "少炒", 1), rating("糖醋排骨", 5, 1)]),
    ]
    records, _ = run(tmp_path, session, cases(present, absent, wrong), {"MemoryExtraction": got})

    assert [r["failures"] for r in records] == [[], [], ["extra_item:rating"]]
    assert [r["passed"] for r in records] == [True, True, False]
    assert [r["optional_matched"] for r in records] == [1, 0, 0]
    summary = summarize_run(records)
    # Optional items count nowhere: no expected rating, and only the wrong one is scored.
    assert summary["items"]["rating"] == {"expected": 0, "got": 1, "matched": 0,
                                          "precision": 0.0, "recall": None}
    assert summary["items"]["note"]["recall"] == 1.0
    assert summary["dish_resolution"] == {"judged": 3, "correct": 3, "accuracy": 1.0}


def test_an_optional_item_never_takes_a_required_match(tmp_path, session, seeded):
    listed = [{"recipe_id": 1, "title": "糖醋排骨", "saved_on": "2026-12-01"}]
    both = case(id="both", recent=listed, expect=[
        {"type": "rating", "recipe_id": 1, "score": [1, 3], "optional": True},
        {"type": "rating", "recipe_id": 1, "score": [2, 2]},
    ])
    records, _ = run(tmp_path, session, cases(both),
                     {"MemoryExtraction": [extraction([rating("糖醋排骨", 2, 1)])]})
    assert records[0]["failures"] == [] and records[0]["items_matched"] == 1


def test_optional_only_case_is_not_a_no_memory_case(tmp_path, session, seeded):
    maybe = case(id="maybe", expect=[{"type": "preference", "action": "add", "means": "清淡",
                                      "optional": True}])
    records, _ = run(tmp_path, session, cases(maybe),
                     {"MemoryExtraction": [extraction([])]})
    assert records[0]["passed"] is True
    assert summarize_run(records)["false_memory"]["cases"] == 0


def test_optional_must_be_a_bool():
    bad = case(id="x", expect=[{"type": "rule", "food": "葱", "kind": "dislike",
                                "optional": "maybe"}])
    with pytest.raises(InputError, match="case x"):
        parse_cases({"cases": [bad]}, "test")


# ---- or_choose and rescoring ----


def test_or_choose_accepts_a_choice_that_offers_the_recipe(tmp_path, session, seeded):
    card = [{"recipe_id": 1, "title": "糖醋排骨"}, {"recipe_id": 2, "title": "清蒸鲈鱼"}]
    loose = [{"type": "rating", "recipe_id": 1, "or_choose": True, "score": [4, 5]}]
    strict = [{"type": "rating", "recipe_id": 1, "score": [4, 5]}]
    other = [{"type": "rating", "recipe_id": 3, "or_choose": True, "score": [4, 5]}]
    items = [
        case(id="named", card=card, expect=loose),
        case(id="loose", card=card, expect=loose),
        case(id="strict", card=card, expect=strict),
        case(id="other", card=card, expect=other),
    ]
    got = [extraction([rating("糖醋排骨", 5, 1)])] + [extraction([rating("这个菜", 5)])] * 3
    records, _ = run(tmp_path, session, cases(*items), {"MemoryExtraction": got})

    assert records[1]["got"][0]["resolution"] == {"kind": "choose", "candidates": [1, 2]}
    assert [r["passed"] for r in records] == [True, True, False, False]
    assert [r["failures"] for r in records[2:]] == [["wrong_dish:rating"]] * 2
    assert summarize_run(records)["dish_resolution"] == {"judged": 4, "correct": 2,
                                                        "accuracy": 0.5}


@pytest.mark.parametrize(
    "bad",
    [
        {"type": "rating", "choose": [1, 2], "or_choose": True, "score": [1, 2]},
        {"type": "note", "not_found": True, "or_choose": True, "means": "x"},
        {"type": "note", "recipe_id": 1, "or_choose": "sometimes", "means": "x"},
    ],
)
def test_or_choose_is_checked(bad):
    with pytest.raises(InputError, match="case x"):
        parse_cases({"cases": [case(id="x", expect=[bad])]}, "test")


def test_rescore_a_finished_run_against_new_expectations(tmp_path, session, seeded):
    from minemydinner.evaluation.memory import rescore

    card = [{"recipe_id": 1, "title": "糖醋排骨"}, {"recipe_id": 2, "title": "清蒸鲈鱼"}]
    first = case(id="deictic", message="消息文本甲", card=card, only_memory=True,
                 expect=[{"type": "rating", "recipe_id": 1, "score": [4, 5]}])
    second = case(id="quiet", message="消息文本乙")
    got = [extraction([rating("这个菜", 5)], True),
           extraction([{"type": "preference", "text": "模型文本丙", "action": "add",
                        "target": None}])]
    records, _ = run(tmp_path, session, cases(first, second), {"MemoryExtraction": got})
    folder = write_run(tmp_path, "20261204T000000Z-demo", {"run_id": "r", "complete": True},
                       [records])
    assert [r["passed"] for r in records] == [False, False]

    def write_cases(deictic_expect, quiet_expect):
        path = tmp_path / "cases_demo.yaml"
        document = {"cases": [{**first, "expect": deictic_expect},
                              {**second, "expect": quiet_expect}]}
        path.write_text(yaml.safe_dump(document, allow_unicode=True), encoding="utf-8")
        return path

    loosened = write_cases(
        [{"type": "rating", "recipe_id": 1, "or_choose": True, "score": [4, 5]}],
        [{"type": "preference", "action": "add", "means": "x", "optional": True}],
    )
    summary, rescored = rescore(loosened, folder)

    assert [r["passed"] for r in rescored[0]] == [True, True]
    assert summary["runs"][0]["false_memory"]["cases"] == 0
    assert summary["runs"][0]["per_message"]["calls"] == 1.0
    assert summary["source"]["run_id"] == "r"
    assert [entry["passed_runs"] for entry in summary["cases"]] == ["1/1", "1/1"]

    # The CLI writes rescored_summary.json with no message or model text, and needs neither
    # the database nor a clean tree.
    code = main(["--rescore", str(folder), "--cases", str(loosened)])
    assert code == 0
    text = (folder / "rescored_summary.json").read_text(encoding="utf-8")
    for secret in ("消息文本甲", "消息文本乙", "模型文本丙", "糖醋排骨"):
        assert secret not in text
    assert json.loads(text)["cases"][0]["id"] == "deictic"


def test_rescore_refuses_unknown_cases_and_unrun_conflicts(tmp_path, session, seeded):
    from minemydinner.evaluation.memory import rescore

    records, _ = run(tmp_path, session, cases(case(id="a", card=CARD)),
                     {"MemoryExtraction": [extraction([])]})
    folder = write_run(tmp_path, "run", {}, [records])
    other = tmp_path / "other.yaml"
    other.write_text(yaml.safe_dump({"cases": [case(id="b")]}), encoding="utf-8")
    with pytest.raises(InputError, match="case a"):
        rescore(other, folder)
    conflicts = tmp_path / "conflicts.yaml"
    conflicts.write_text(yaml.safe_dump({"cases": [case(id="a", card=CARD,
                                                        expect_conflicts=[3])]},
                                        allow_unicode=True), encoding="utf-8")
    with pytest.raises(InputError, match="now expects conflicts"):
        rescore(conflicts, folder)
    assert main(["--rescore", str(folder), "--cases", str(conflicts)]) == 2


# ---- rescore fixes ----


def _cases_file(tmp_path, *items):
    path = tmp_path / "cases_x.yaml"
    path.write_text(yaml.safe_dump({"cases": list(items)}, allow_unicode=True),
                    encoding="utf-8")
    return path


def test_rescore_refuses_a_dropped_conflict_expectation(tmp_path, session, seeded):
    from minemydinner.evaluation.memory import rescore

    with_conflicts = case(id="a", card=CARD, expect_conflicts=[3], expect=[
        {"type": "preference", "action": "add", "means": "不爱吃辣"}])
    add = {"type": "preference", "text": "不爱吃辣", "action": "add", "target": None}
    records, _ = run(tmp_path, session, cases(with_conflicts),
                     {"MemoryExtraction": [extraction([add])],
                      "PlanConflict": [{"recipe_ids": [3]}]})
    folder = write_run(tmp_path, "run", {}, [records])
    dropped = {k: v for k, v in with_conflicts.items() if k != "expect_conflicts"}
    with pytest.raises(InputError, match="no longer expects conflicts"):
        rescore(_cases_file(tmp_path, dropped), folder)


@pytest.mark.parametrize(
    "change",
    [
        {"message": "另一句话"},
        {"locale": "en"},
        {"preferences": [{"key": "p1", "text": "喜欢清淡"}]},
        {"earlier": [{"role": "user", "text": "你好"}]},
        {"card": [{"recipe_id": 1, "title": "糖醋排骨"}]},
        {"library": LIBRARY + [{"recipe_id": 9, "title": "新菜"}]},
    ],
)
def test_rescore_refuses_changed_inputs(tmp_path, session, seeded, change):
    from minemydinner.evaluation.memory import rescore

    records, _ = run(tmp_path, session, cases(case(id="a")),
                     {"MemoryExtraction": [extraction([])]})
    folder = write_run(tmp_path, "run", {}, [records])
    # Expectations may change freely.
    rescore(_cases_file(tmp_path, case(id="a", only_memory=False, expect=[
        {"type": "rule", "food": "葱", "kind": "dislike", "optional": True}])), folder)
    with pytest.raises(InputError, match="case a"):
        rescore(_cases_file(tmp_path, case(id="a", **change)), folder)


def test_rescore_of_an_old_record_checks_message_and_locale(tmp_path, session, seeded,
                                                             capsys):
    from minemydinner.evaluation.memory import rescore

    records, _ = run(tmp_path, session, cases(case(id="a")),
                     {"MemoryExtraction": [extraction([])]})
    old = {k: v for k, v in records[0].items() if k not in ("input_sha256", "library_sha256")}
    folder = write_run(tmp_path, "run", {}, [[old]])
    summary, _ = rescore(_cases_file(tmp_path, case(id="a", preferences=[
        {"key": "p1", "text": "x"}])), folder)
    assert summary["records_with_unchecked_context"] == 1
    with pytest.raises(InputError, match="message or locale"):
        rescore(_cases_file(tmp_path, case(id="a", message="另一句话")), folder)
    assert main(["--rescore", str(folder), "--cases", str(_cases_file(tmp_path, case(id="a")))]
                ) == 0
    assert "only their message and locale were checked" in capsys.readouterr().out


def test_rescore_with_unchanged_expectations_reproduces_the_run(tmp_path, session, seeded):
    from minemydinner.evaluation.memory import rescore

    listed = [{"recipe_id": 1, "title": "糖醋排骨", "saved_on": "2026-12-01"}]
    items = [
        case(id="ok", recent=listed, only_memory=True,
             expect=[{"type": "rating", "recipe_id": 1, "score": [1, 2]}]),
        case(id="miss", recent=listed, expect=[
            {"type": "note", "recipe_id": 1, "means": "x"},
            {"type": "rule", "food": "葱", "kind": "dislike", "optional": True}]),
        case(id="quiet", only_memory=False),
        case(id="conflict", card=CARD, expect_conflicts=[3], expect=[
            {"type": "preference", "action": "add", "means": "不爱吃辣"}]),
    ]
    add = {"type": "preference", "text": "不爱吃辣", "action": "add", "target": None}
    got = [extraction([rating("糖醋排骨", 1, 1)], True),
           extraction([rating("糖醋排骨", 4, 1), {"type": "rule", "food": "葱",
                                                 "kind": "dislike"}]),
           extraction([add], True),
           extraction([add])]
    records, _ = run(tmp_path, session, cases(*items),
                     {"MemoryExtraction": got, "PlanConflict": [{"recipe_ids": [3, 4]}]})
    folder = write_run(tmp_path, "run", {}, [records])
    summary, rescored = rescore(_cases_file(tmp_path, *items), folder)

    keys = ("passed", "failures", "per_type", "items_matched", "optional_matched",
            "dish_judged", "action_judged", "spot_check", "gate", "conflicts")
    def plain(value):  # as JSON stores it (tuples become lists)
        return json.loads(json.dumps(value, ensure_ascii=False))

    assert plain([{k: r[k] for k in keys} for r in rescored[0]]) == plain(
        [{k: r[k] for k in keys} for r in records]
    )
    assert [r["passed"] for r in records] == [True, False, False, False]
    assert plain(summary["runs"][0]) == plain(summarize_run(records))


def test_or_choose_on_an_optional_note(tmp_path, session, seeded):
    card = [{"recipe_id": 1, "title": "糖醋排骨"}, {"recipe_id": 2, "title": "清蒸鲈鱼"}]
    expect = [
        {"type": "rating", "recipe_id": 1, "score": [4, 5]},
        {"type": "note", "recipe_id": 2, "or_choose": True, "means": "x", "optional": True},
    ]
    given = case(id="given", card=card, expect=expect)
    skipped = case(id="skipped", card=card, expect=expect)
    got = [extraction([rating("糖醋排骨", 5, 1), note("这个菜", "x")]),
           extraction([rating("糖醋排骨", 5, 1)])]
    records, _ = run(tmp_path, session, cases(given, skipped), {"MemoryExtraction": got})

    assert records[0]["got"][1]["resolution"]["kind"] == "choose"
    assert [r["passed"] for r in records] == [True, True]
    assert [r["optional_matched"] for r in records] == [1, 0]


def test_or_choose_pairs_required_before_optional(tmp_path, session, seeded):
    card = [{"recipe_id": 1, "title": "糖醋排骨"}, {"recipe_id": 2, "title": "清蒸鲈鱼"}]
    # Both could take the one deictic note; the required one must get it.
    both = case(id="both", card=card, expect=[
        {"type": "note", "recipe_id": 1, "or_choose": True, "means": "x", "optional": True},
        {"type": "note", "recipe_id": 2, "or_choose": True, "means": "y"},
    ])
    records, _ = run(tmp_path, session, cases(both),
                     {"MemoryExtraction": [extraction([note("这个菜", "x")])]})
    assert records[0]["failures"] == [] and records[0]["optional_matched"] == 0
    assert records[0]["items_matched"] == 1


def test_rescore_reports_malformed_lines(tmp_path):
    from minemydinner.evaluation.memory import rescore

    folder = tmp_path / "run"
    folder.mkdir()
    cases_path = _cases_file(tmp_path, case(id="a"))
    (folder / "results.jsonl").write_text('{"case": "a"}\n', encoding="utf-8")
    with pytest.raises(InputError, match="line 1: missing got"):
        rescore(cases_path, folder)
    (folder / "results.jsonl").write_text("\n{not json\n", encoding="utf-8")
    with pytest.raises(InputError, match="line 2: not JSON"):
        rescore(cases_path, folder)
    assert main(["--rescore", str(folder), "--cases", str(cases_path)]) == 2


@pytest.mark.parametrize("extra", [["--runs", "2"], ["--results-dir", "x"]])
def test_rescore_refuses_run_options(tmp_path, capsys, extra):
    cases_path = _cases_file(tmp_path, case(id="a"))
    assert main(["--rescore", str(tmp_path), "--cases", str(cases_path), *extra]) == 2
    assert "--rescore takes only --cases" in capsys.readouterr().err


# ---- rescore polish ----


def test_the_hashed_input_is_what_extract_memory_sends(tmp_path, session, seeded):
    import hashlib

    from minemydinner.evaluation.memory import input_hashes

    full = case(
        id="full", message="糖醋排骨太甜了",
        preferences=[{"key": "p1", "text": "不爱吃甜"}],
        rules=[{"type": "dislike", "food": "葱"}],
        recent=[{"recipe_id": 1, "title": "糖醋排骨", "saved_on": "2026-12-01"}],
        card=CARD, earlier=[{"role": "assistant", "text": "[plan: 辣子鸡, 清炒西兰花]"}],
    )
    loaded = cases(full)
    records, model = run(tmp_path, session, loaded, {"MemoryExtraction": [extraction([])]})

    sent = model.sent[0][1].content
    assert records[0]["input_sha256"] == hashlib.sha256(sent.encode("utf-8")).hexdigest()
    assert records[0]["input_sha256"] == input_hashes(loaded[0])["input_sha256"]


def test_rescore_refuses_a_changed_card_beside_a_conversation(tmp_path, session, seeded):
    from minemydinner.evaluation.memory import rescore

    talk = [{"recipe_id": 1, "title": "糖醋排骨"}]
    base = case(id="a", conversation=talk, card=CARD)
    records, _ = run(tmp_path, session, cases(base), {"MemoryExtraction": [extraction([])]})
    folder = write_run(tmp_path, "run", {}, [records])
    rescore(_cases_file(tmp_path, base), folder)
    swapped = case(id="a", conversation=talk, card=list(reversed(CARD)))
    with pytest.raises(InputError, match="plan card"):
        rescore(_cases_file(tmp_path, swapped), folder)
    # A record from before the card hash keeps the other checks only.
    old = {k: v for k, v in records[0].items() if k != "card_sha256"}
    folder = write_run(tmp_path, "old", {}, [[old]])
    rescore(_cases_file(tmp_path, swapped), folder)


def test_rescore_needs_a_readable_summary(tmp_path, session, seeded):
    from minemydinner.evaluation.memory import rescore

    records, _ = run(tmp_path, session, cases(case(id="a")),
                     {"MemoryExtraction": [extraction([])]})
    folder = write_run(tmp_path, "run", {}, [records])
    cases_path = _cases_file(tmp_path, case(id="a"))
    (folder / "summary.json").unlink()
    with pytest.raises(InputError, match="summary.json"):
        rescore(cases_path, folder)
    for broken in ("{not json", "[1, 2]"):
        (folder / "summary.json").write_text(broken, encoding="utf-8")
        with pytest.raises(InputError, match="summary.json"):
            rescore(cases_path, folder)
    assert main(["--rescore", str(folder), "--cases", str(cases_path)]) == 2


# ---- memory_v3: today, notes per listed dish, complaint and note action ----

FISH = [{"recipe_id": 2, "title": "清蒸鲈鱼", "saved_on": "2026-12-03"}]
FISH_NOTES = {2: [{"label": "n1", "text": "咸了，减盐"}, {"label": "n2", "text": "蒸八分钟"}]}


def v3_note(dish, text, recipe_id=None, complaint=False, action="add", target=None):
    return {"type": "note", "dish": dish, "recipe_id": recipe_id, "text": text,
            "complaint": complaint, "action": action, "target": target}


def test_new_case_keys_parse_and_build_the_context():
    from datetime import date

    from minemydinner.evaluation.memory import DEFAULT_TODAY, case_context
    from minemydinner.memory.extraction import context_block

    dated, plain = cases(
        case(id="dated", today="2026-12-05", recent=FISH, notes=FISH_NOTES,
             expect=[{"type": "note", "recipe_id": 2, "means": "x", "complaint": True,
                      "action": "replaces", "target": "n1"}]),
        case(id="plain", recent=FISH),
    )
    assert dated.today == date(2026, 12, 5)
    expect = dated.expect[0]
    assert (expect.complaint, expect.action, expect.target) == (True, "replaces", "n1")
    context = case_context(dated)
    assert context.today == date(2026, 12, 5)
    assert [(n.label, n.text) for n in context.dish_notes[2]] == [
        ("n1", "咸了，减盐"), ("n2", "蒸八分钟")]
    assert len({n.key for n in context.dish_notes[2]}) == 2
    block = context_block(context)
    assert "Today: 2026-12-05 (Saturday)" in block
    assert "  - n1: 咸了，减盐" in block
    # A case with no `today` gets the fixed default, so its hashed input is stable.
    assert case_context(plain).today == DEFAULT_TODAY
    assert case_context(plain).dish_notes == {}
    assert plain.expect == [] and plain.notes is None


@pytest.mark.parametrize(
    "bad",
    [
        # Notes only on listed dishes.
        {"notes": {2: [{"label": "n1", "text": "x"}]}},
        # Labels are unique across the case.
        {"recent": FISH + [{"recipe_id": 1, "title": "糖醋排骨", "saved_on": "2026-12-01"}],
         "notes": {2: [{"label": "n1", "text": "x"}], 1: [{"label": "n1", "text": "y"}]}},
        # At most NOTES_PER_DISH notes per dish.
        {"recent": FISH, "notes": {2: [{"label": f"n{i}", "text": "x"} for i in range(6)]}},
        # same / replaces need a target that is a label of that dish's notes.
        {"recent": FISH, "notes": FISH_NOTES,
         "expect": [{"type": "note", "recipe_id": 2, "means": "x", "action": "same"}]},
        {"recent": FISH, "notes": FISH_NOTES,
         "expect": [{"type": "note", "recipe_id": 2, "means": "x", "action": "same",
                     "target": "n9"}]},
        {"recent": FISH, "notes": FISH_NOTES,
         "expect": [{"type": "note", "recipe_id": 2, "means": "x", "action": "add",
                     "target": "n1"}]},
        {"card": CARD, "recent": FISH, "notes": FISH_NOTES,
         "expect": [{"type": "note", "recipe_id": 3, "means": "x", "action": "same",
                     "target": "n1"}]},
        {"recent": FISH, "notes": FISH_NOTES,
         "expect": [{"type": "note", "not_found": True, "means": "x", "action": "same",
                     "target": "n1"}]},
        {"expect": [{"type": "note", "recipe_id": 2, "means": "x", "complaint": "yes"}]},
        {"today": "yesterday"},
    ],
)
def test_loader_rejects_bad_note_keys(bad):
    with pytest.raises(InputError, match="case x"):
        parse_cases({"cases": [case(id="x", **bad)]}, "test")


def test_complaint_and_note_action_failures_and_totals(tmp_path, session, seeded):
    base = {"recent": FISH, "notes": FISH_NOTES}

    def expect(**keys):
        return [{"type": "note", "recipe_id": 2, "means": "x", **keys}]

    items = [
        case(id="missed", **base, expect=expect(complaint=True)),
        case(id="extra", **base, expect=expect(complaint=False)),
        case(id="lost_same", **base, expect=expect(action="add")),
        case(id="lost_replaces", **base, expect=expect(action="add")),
        case(id="target", **base, expect=expect(action="same", target="n1")),
        case(id="added", **base, expect=expect(action="replaces", target="n1")),
        case(id="both", **base,
             expect=expect(complaint=False, action="replaces", target="n1")),
        case(id="ok", **base, expect=expect(complaint=True, action="same", target="n1")),
        # No complaint or action expectation: neither is checked.
        case(id="unstated", **base, expect=expect()),
    ]
    got = [
        extraction([v3_note("清蒸鲈鱼", "x", 2, complaint=False)]),
        extraction([v3_note("清蒸鲈鱼", "x", 2, complaint=True)]),
        extraction([v3_note("清蒸鲈鱼", "x", 2, action="same", target="n1")]),
        extraction([v3_note("清蒸鲈鱼", "x", 2, action="replaces", target="n2")]),
        extraction([v3_note("清蒸鲈鱼", "x", 2, action="same", target="n2")]),
        extraction([v3_note("清蒸鲈鱼", "x", 2)]),
        extraction([v3_note("清蒸鲈鱼", "x", 2, complaint=True)]),
        extraction([v3_note("清蒸鲈鱼", "x", 2, complaint=True, action="same", target="n1")]),
        extraction([v3_note("清蒸鲈鱼", "x", 2, complaint=True, action="replaces",
                            target="n2")]),
    ]
    records, _ = run(tmp_path, session, cases(*items), {"MemoryExtraction": got})

    assert {r["case"]: r["failures"] for r in records} == {
        "missed": ["complaint_missed"],
        "extra": ["complaint_extra"],
        "lost_same": ["note_lost"],
        "lost_replaces": ["note_lost"],
        "target": ["note_action_other"],
        "added": ["note_action_other"],
        "both": ["complaint_extra", "note_action_other"],
        "ok": [],
        "unstated": [],
    }
    # The dish was right every time: dish resolution does not count the marker or action.
    assert all(r["dish_judged"] == (1, 1) for r in records)
    # The two memory_v3 thresholds, read straight off the summary.
    assert summarize_run(records)["notes"] == {"complaint_missed": 1, "note_lost": 2}


def test_note_action_after_code_mirrors_apply(tmp_path, session, seeded):
    from minemydinner.memory import apply

    assert memory_eval.note_actions is apply.note_actions
    two = FISH + [{"recipe_id": 1, "title": "糖醋排骨", "saved_on": "2026-12-01"}]
    notes = {**FISH_NOTES, 1: [{"label": "n3", "text": "少放糖"}]}
    one = case(id="labels", recent=two, notes=notes)
    got = [extraction([
        # Unknown label: an add.
        v3_note("清蒸鲈鱼", "a", 2, action="same", target="n9"),
        # Another dish's label: an add.
        v3_note("清蒸鲈鱼", "b", 2, action="replaces", target="n3"),
        # Two items on one label: the first wins, the second is an add.
        v3_note("清蒸鲈鱼", "c", 2, action="replaces", target="n1"),
        v3_note("清蒸鲈鱼", "d", 2, action="same", target="n1"),
        v3_note("糖醋排骨", "e", 1, action="same", target="n3"),
        # No single dish: an add.
        v3_note("鲈鱼排骨", "f", None, action="same", target="n2"),
    ])]
    records, _ = run(tmp_path, session, cases(one), {"MemoryExtraction": got})

    after = [(g.get("action_after_code"), g.get("target_after_code"))
             for g in records[0]["got"]]
    assert after == [("add", None), ("add", None), ("replaces", "n1"), ("add", None),
                     ("same", "n3"), ("add", None)]


def test_runner_resolves_with_the_dictionary_aliases(monkeypatch, tmp_path, session, seeded):
    seen = []
    real = memory_eval.resolve_dish

    def spy(*args, **kwargs):
        seen.append(args[5] if len(args) > 5 else kwargs.get("aliases"))
        return real(*args, **kwargs)

    monkeypatch.setattr(memory_eval, "resolve_dish", spy)
    one = case(id="a", recent=FISH, expect=[{"type": "rating", "recipe_id": 2, "score": [4, 5]}])
    run(tmp_path, session, cases(one), {"MemoryExtraction": [extraction([rating("鲈鱼", 4, 2)])]})
    assert seen == [dictionary_aliases(session)]


def test_old_cases_score_unchanged():
    """Review Focus 5: round 2's stored records, scored by today's code against the
    development set (whose old cases are untouched), pass and fail exactly as they did."""
    from pathlib import Path

    from minemydinner.evaluation.memory import DEV_CASES, RUNS_ROOT, case_failures, score_case

    path = Path(RUNS_ROOT) / "20261204T125525Z-dev" / "results.jsonl"
    if not path.exists():
        pytest.skip("round 2's results.jsonl is git-ignored and not on this machine")
    _, loaded = load_cases(DEV_CASES)
    by_id = {c.id: c for c in loaded}
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
               if line.strip()]
    assert len(records) == 198
    for record in records:
        one = by_id[record["case"]]
        gate = {**record["gate"], "expected": one.only_memory}
        conflicts = record["conflicts"]
        if conflicts is not None:
            conflicts = {**conflicts, "expected": sorted(one.expect_conflicts or [])}
        failures = case_failures(one, record["got"], record["extraction_failed"], gate,
                                 conflicts)
        assert (record["case"], failures) == (record["case"], record["failures"])
        scored = json.loads(json.dumps(score_case(one, record["got"]), ensure_ascii=False))
        for key in ("per_type", "items_matched", "optional_matched", "dish_judged",
                    "action_judged"):
            assert scored[key] == record[key], (record["case"], key)
    assert sum(r["passed"] for r in records) == 194


# ---- plan 2b Task 8: the agent engine (scripted agent, no paid call) ----


AGENT_PLAN_ARGS = {"brief": "Dinner.", "request": {"dishes": 1, "soups": 0}}
RECENT_ZH = [
    {"recipe_id": 1, "title": "糖醋排骨", "saved_on": "2026-12-02"},
    {"recipe_id": 3, "title": "辣子鸡", "saved_on": "2026-11-30"},
]


def agent_call(name, args):
    return {"name": name, "args": args, "id": "x"}


def agent_says(*items, content=""):
    """One scripted model message with the given tool calls."""
    from langchain_core.messages import AIMessage

    return AIMessage(content=content, tool_calls=list(items))


def agent_reply(text="记下了。"):
    from langchain_core.messages import AIMessage

    return AIMessage(text)


def agent_client(tmp_path, factory, model, embeddings=None):
    """A real LLMClient whose agent (chat_agent_eval) and planner (planning_eval) tasks run
    on the scripted model, and whose embeddings are `embeddings` (a fake)."""
    from decimal import Decimal

    from minemydinner.agent.labels import replace_nicknames, restore_labels
    from minemydinner.evaluation.planning import AGENT_EVAL_TASK
    from minemydinner.evaluation.planning import EVAL_TASK as PLANNING_TASK
    from minemydinner.llm.client import LLMClient
    from minemydinner.llm.config import load_llm_config

    # Registers the fakes and writes the config.
    make_llm_client(tmp_path, factory, model, embeddings=embeddings)
    path = tmp_path / "models.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    for task in (AGENT_EVAL_TASK, PLANNING_TASK):
        document["tasks"][task] = {"primary": "deepseek", "essential": False,
                                   "timeout_seconds": 30}
    path.write_text(yaml.safe_dump(document, allow_unicode=True), encoding="utf-8")
    return LLMClient(load_llm_config(path), factory, Decimal("20"),
                     pre_hooks=(replace_nicknames,), post_hooks=(restore_labels,))


def agent_run(tmp_path, session, raw_case, replies):
    """One case through the agent engine; the record and the scripted model."""
    from langgraph.store.memory import InMemoryStore

    from minemydinner.evaluation.memory import agent_engine, run_agent_case
    from tests.test_main_engine import serialized

    model = ScriptedChatModel(replies=replies)
    factory = serialized(rollback_session_factory(session))
    client = agent_client(tmp_path, factory, model)
    graph, deps = agent_engine(factory, client)
    record = run_agent_case(graph, deps, factory, InMemoryStore(), cases(raw_case)[0], 1)
    return record, model


def block_of(model) -> str:
    """The context block the agent's first model call was sent."""
    return model.sent[0][1].content


def test_agent_case_scores_a_rating(tmp_path, session, seeded):
    one = case(id="r", message="辣子鸡太好吃了", recent=RECENT_ZH, only_memory=True,
               expect=[{"type": "rating", "recipe_id": 3, "score": [4, 5]}])
    record, model = agent_run(
        tmp_path, session, one,
        [agent_says(agent_call("save_rating", {"recipe_id": 3, "score": 5})), agent_reply()],
    )
    assert record["passed"], record["failures"]
    (got,) = record["got"]
    assert (got["type"], got["score"], got["resolution"]) == (
        "rating", 5, {"kind": "one", "recipe_id": 3})
    assert record["gate"]["expected"] is True and record["gate"]["got"] is True
    # The same keys as a record of the extraction engine.
    extraction_keys = set(_one_record(tmp_path, session))
    assert set(record) == extraction_keys
    # The case's date and its saved dishes, as the agent saw them.
    block = block_of(model)
    assert "Today: 2026-12-04" in block
    assert "- 1 糖醋排骨 (saved 2026-12-02)" in block
    assert "- 3 辣子鸡 (saved 2026-11-30)" in block
    summary = summarize_run([record])
    assert summary["items"]["rating"]["precision"] == 1.0
    assert summary["gate"]["false_gates"] == 0 and summary["gate"]["false_gate_cases"] == 1


def test_agent_case_false_memory(tmp_path, session, seeded):
    one = case(id="none", message="谢谢", only_memory=False, expect=[])
    preference = {"text": "喜欢清淡", "action": "add", "target": None}
    record, _ = agent_run(
        tmp_path, session, one,
        [agent_says(agent_call("save_preference", preference)), agent_reply()],
    )
    assert "false_memory" in record["failures"]
    assert record["got"][0]["type"] == "preference"
    # only_memory false: the gate is not scored on the agent engine.
    assert record["gate"]["expected"] is None
    summary = summarize_run([record])
    assert summary["false_memory"] == {"cases": 1, "with_items": 1, "rate": 1.0}


def test_agent_case_false_gate(tmp_path, session, seeded):
    from minemydinner.agent.request import MAIN_PROMPT_VERSION
    from tests.recorded import runs_in_test

    one = case(id="g", message="辣子鸡太好吃了", recent=RECENT_ZH, only_memory=True,
               expect=[{"type": "rating", "recipe_id": 3, "score": [4, 5]}])
    record, model = agent_run(
        tmp_path, session, one,
        [
            agent_says(agent_call("save_rating", {"recipe_id": 3, "score": 5})),
            agent_says(agent_call("make_plan", AGENT_PLAN_ARGS)),
            agent_reply(),
        ],
    )
    assert record["failures"] == ["false_gate"]
    assert record["gate"]["plan_calls"] == ["make_plan"]
    assert record["gate"]["got"] is False
    # The stub ran: the tool answered "done", and no planner ran.
    assert len(model.sent) == 3
    assert not [r for r in runs_in_test(session) if r.prompt_version != MAIN_PROMPT_VERSION]
    assert record["extraction"]["stubbed"] == ["make_plan"]
    summary = summarize_run([record])
    assert summary["gate"]["false_gates"] == 1


def test_a_refused_plan_call_is_no_gate_and_the_rule_runs(tmp_path, session, seeded):
    """Ruling R4: save_rule runs for real (with the seeded card) and is never a gate; a plan
    call that SoloToolMiddleware refuses never reached the stub, so it is not a gate."""
    from minemydinner.models import DietaryRule

    one = case(id="rule", message="我不吃香菜", only_memory=True,
               card=[{"recipe_id": 1, "title": "糖醋排骨"}, {"recipe_id": 4, "title": "清炒西兰花"}],
               expect=[{"type": "rule", "food": "香菜", "kind": "restriction"}])
    record, model = agent_run(
        tmp_path, session, one,
        [
            agent_says(
                agent_call("save_rule", {"food": "香菜", "kind": "restriction"}),
                agent_call("make_plan", AGENT_PLAN_ARGS),
            ),
            agent_reply(),
        ],
    )
    assert record["passed"], record["failures"]
    assert record["gate"]["plan_calls"] == []
    assert record["got"] == [{**record["got"][0], "type": "rule", "food": "香菜",
                              "kind": "restriction"}]
    assert session.query(DietaryRule).count() == 0  # cleared after the case
    block = block_of(model)
    assert "- 1 糖醋排骨 (meat dish)" in block and "- 4 清炒西兰花 (meat dish)" in block


def test_agent_case_note_label_maps_back(tmp_path, session, seeded):
    """The case labels the card dish's note n2; the agent's block lists the card first, so
    the agent sees it as n1. The replaces is scored against the case's own label."""
    one = case(
        id="n", message="辣子鸡这次辣度正好，照这样做", only_memory=True,
        recent=[{"recipe_id": 1, "title": "糖醋排骨", "saved_on": "2026-12-02"}],
        card=[{"recipe_id": 3, "title": "辣子鸡"}],
        notes={1: [{"label": "n1", "text": "醋少放一点"}],
               3: [{"label": "n2", "text": "太辣了，少放辣椒"}]},
        expect=[{"type": "note", "recipe_id": 3, "action": "replaces", "target": "n2",
                 "complaint": False, "means": "辣度正好"}],
    )
    note = {"recipe_id": 3, "text": "辣度正好，照这次做", "complaint": False,
            "action": "replaces", "target": "n1"}
    record, model = agent_run(
        tmp_path, session, one,
        [agent_says(agent_call("save_note", note)), agent_reply()],
    )
    block = block_of(model)
    assert "- 3 辣子鸡: n1 太辣了，少放辣椒" in block
    assert "- 1 糖醋排骨: n2 醋少放一点" in block
    assert record["passed"], record["failures"]
    (got,) = record["got"]
    assert (got["action_after_code"], got["target_after_code"]) == ("replaces", "n2")


def test_agent_case_choose(tmp_path, session, seeded):
    one = case(id="c", message="鸡腿有点柴", only_memory=True,
               library=[*LIBRARY, {"recipe_id": 16, "title": "香煎鸡腿"},
                        {"recipe_id": 17, "title": "香烤鸡腿"}],
               recent=[{"recipe_id": 16, "title": "香煎鸡腿", "saved_on": "2026-12-03"},
                       {"recipe_id": 17, "title": "香烤鸡腿", "saved_on": "2026-12-01"}],
               expect=[{"type": "rating", "choose": [16, 17], "score": [1, 3]}])
    ask = {"kind": "rating", "dish": "鸡腿", "candidates": [16, 17], "score": 2}
    record, _ = agent_run(
        tmp_path, session, one, [agent_says(agent_call("ask_which_dish", ask)), agent_reply()]
    )
    assert record["passed"], record["failures"]
    (got,) = record["got"]
    assert got["resolution"] == {"kind": "choose", "candidates": [16, 17]}


def test_agent_case_conflicts_are_reported_only(tmp_path, session, seeded):
    one = case(id="p", message="我最近不爱吃甜的", only_memory=True,
               card=[{"recipe_id": 1, "title": "糖醋排骨"}, {"recipe_id": 4, "title": "清炒西兰花"}],
               expect=[{"type": "preference", "action": "add", "means": "不爱吃甜"}],
               expect_conflicts=[1])
    preference = {"text": "不爱吃甜的", "action": "add", "target": None}
    record, _ = agent_run(
        tmp_path, session, one,
        [agent_says(agent_call("save_preference", preference)),
         agent_reply("记下了。糖醋排骨偏甜，要换掉吗？")],
    )
    assert record["passed"], record["failures"]
    assert record["conflicts"]["got"] == [1] and record["conflicts"]["reply_names"] is True
    missed, _ = agent_run(
        tmp_path, session, {**one, "id": "p2"},
        [agent_says(agent_call("save_preference", preference)), agent_reply("记下了。")],
    )
    # Not named: reported, never a failure.
    assert missed["passed"] and missed["conflicts"]["reply_names"] is False


def test_agent_conditions_record_main_prompt(tmp_path, session, seeded):
    import hashlib

    from minemydinner.agent.main.tools import MAIN_TOOLS_VERSION
    from minemydinner.agent.request import MAIN_PROMPT_VERSION, PROMPT_DIR
    from minemydinner.evaluation.memory import DEV_CASES, run_conditions

    model = ScriptedChatModel(replies=[agent_reply()])
    client = agent_client(tmp_path, rollback_session_factory(session), model)
    conditions = run_conditions(DEV_CASES, "development", client, 3, "abc", engine="agent")
    assert conditions["engine"] == "agent"
    assert MAIN_PROMPT_VERSION == "main_v4"
    assert conditions["prompt_versions"] == {"main": MAIN_PROMPT_VERSION}
    text = (PROMPT_DIR / f"{MAIN_PROMPT_VERSION}.md").read_bytes().decode("utf-8")
    lf = hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()
    assert conditions["prompt_files"] == {f"{MAIN_PROMPT_VERSION}.md": lf}
    assert conditions["tools_version"] == MAIN_TOOLS_VERSION
    assert "chat_agent_eval" in conditions["models"]
    assert "memory" not in conditions["prompt_versions"]


def test_extraction_engine_unchanged(monkeypatch, tmp_path, session, seeded):
    record = _one_record(tmp_path, session)
    assert "engine" not in record["gate"]

    def refuse(*args, **kwargs):
        raise AssertionError("the agent engine must not run by default")

    monkeypatch.setattr(memory_eval, "evaluate_agent", refuse)
    monkeypatch.setattr(memory_eval, "agent_engine", refuse)

    def fake_evaluate(client, factory, cases_, aliases, runs, on_record=None, collected=None):
        collected.append([record])
        return collected

    code, summary, _, _ = _main_with(monkeypatch, tmp_path, fake_evaluate)
    assert code == 0
    conditions = summary["conditions"]
    assert conditions["engine"] == "extraction"
    assert set(conditions["prompt_versions"]) == {"memory", "match", "conflict"}
    # Extraction-engine gate scoring is as before: a false gate is a gate on a
    # `only_memory: false` case.
    gate = {"expected": False, "got": True, "would_gate_expected": None, "would_gate": False}
    one = cases(case(id="x", only_memory=False))[0]
    assert memory_eval.case_failures(one, [], False, gate, None) == ["false_gate"]
    summary = summarize_run([{**record, "gate": gate}])
    assert summary["gate"]["false_gates"] == 1 and summary["gate"]["false_gate_cases"] == 1


def test_rescore_keeps_the_agent_gate(tmp_path, session, seeded):
    from minemydinner.evaluation.memory import rescore_record

    one = case(id="g", message="辣子鸡太好吃了", recent=RECENT_ZH, only_memory=True,
               expect=[{"type": "rating", "recipe_id": 3, "score": [4, 5]}])
    record, _ = agent_run(
        tmp_path, session, one,
        [agent_says(agent_call("make_plan", AGENT_PLAN_ARGS)), agent_reply()],
    )
    assert record["failures"] == ["missing_item:rating", "false_gate"]
    again = rescore_record(cases(one)[0], json.loads(json.dumps(record, ensure_ascii=False)))
    assert again["failures"] == record["failures"] and again["gate"] == record["gate"]
    # A case no longer marked only_memory: the agent's gate is not scored.
    relaxed = rescore_record(cases({**one, "only_memory": False})[0], record)
    assert relaxed["gate"]["expected"] is None and relaxed["failures"] == ["missing_item:rating"]


def test_main_runs_the_agent_engine(monkeypatch, tmp_path, session, seeded):
    record, _ = agent_run(
        tmp_path, session, case(id="a", message="谢谢"), [agent_reply("不客气。")]
    )
    seen = {}

    def fake_engine(factory, client):
        seen["engine"] = True
        return "graph", "deps"

    def fake_evaluate_agent(graph, deps, factory, cases_, runs, on_record=None, collected=None,
                            with_embeddings=False, stats=None):
        seen["args"] = (graph, deps, [c.id for c in cases_], runs)
        seen["with_embeddings"] = with_embeddings
        collected.append([record, {**record, "case": "b"}])
        return collected

    def refuse(*args, **kwargs):
        raise AssertionError("the extraction engine must not run")

    monkeypatch.setattr(memory_eval, "agent_engine", fake_engine)
    monkeypatch.setattr(memory_eval, "evaluate_agent", fake_evaluate_agent)
    settings = Settings(_env_file=None, database_url=TEST_URL, test_database_url=TEST_URL)
    monkeypatch.setattr(memory_eval, "get_settings", lambda: settings)
    monkeypatch.setattr(memory_eval, "ensure_clean_tree", lambda: None)
    monkeypatch.setattr(memory_eval, "git_output", lambda *a: "abc\n")
    monkeypatch.setattr(
        memory_eval, "create_engine", lambda url: type("E", (), {"dispose": lambda s: None})()
    )
    monkeypatch.setattr(memory_eval, "sessionmaker", lambda **kw: None)
    monkeypatch.setattr(memory_eval, "check_empty", lambda factory: None)
    monkeypatch.setattr(memory_eval, "seed_dictionary", lambda factory: {})
    monkeypatch.setattr(memory_eval, "clear_app_tables", lambda factory: None)
    monkeypatch.setattr(memory_eval, "evaluate", refuse)
    path = tmp_path / "cases_demo.yaml"
    path.write_text(yaml.safe_dump({"cases": [case(id="a"), case(id="b")]}), encoding="utf-8")
    code = main(["--cases", str(path), "--results-dir", str(tmp_path / "runs"),
                 "--engine", "agent"])
    assert code == 0
    assert seen["args"] == ("graph", "deps", ["a", "b"], 1)
    [folder] = (tmp_path / "runs").iterdir()
    summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    assert summary["conditions"]["engine"] == "agent"
    assert summary["conditions"]["prompt_versions"] == {"main": "main_v4"}
    assert summary["runs"][0]["gate"]["cases"] == 0
    assert seen["with_embeddings"] is False
    assert summary["conditions"]["flags"] == {"with_embeddings": False}


def test_reply_names_skip_a_title_inside_a_longer_one():
    from minemydinner.evaluation.memory import Dish, agent_card_dishes, named_dishes

    library = [Dish(recipe_id=1, title="红烧肉"), Dish(recipe_id=2, title="梅菜红烧肉"),
               Dish(recipe_id=3, title="Garlic Beans")]
    card = library
    assert named_dishes(card, library, "梅菜红烧肉偏咸，要换吗？") == [2]
    assert named_dishes(card, library, "红烧肉和梅菜红烧肉都偏甜") == [1, 2]
    assert named_dishes(card, library, "The garlic beans are sweet.") == [3]
    assert named_dishes(card, library, "记下了。") == []
    # The plan seeded from `conversation` when the case has no card is the one checked.
    one = cases(case(id="c", conversation=[{"recipe_id": 1, "title": "糖醋排骨"}]))[0]
    assert [d.recipe_id for d in agent_card_dishes(one)] == [1]


@pytest.mark.parametrize(
    "extra, words",
    [
        ({"recent": [{"recipe_id": i, "title": t, "saved_on": f"2026-12-0{i}"}
                     for i, t in [(1, "糖醋排骨"), (2, "清蒸鲈鱼"), (3, "辣子鸡"),
                                  (4, "清炒西兰花")]]},
         "4 save dates"),
        ({"recent": [{"recipe_id": 1, "title": "糖醋排骨", "saved_on": "2026-11-20"}]},
         "2026-11-20 is outside"),
        ({"card": [{"recipe_id": 1, "title": "糖醋排骨"}],
          "conversation": [{"recipe_id": 2, "title": "清蒸鲈鱼"}]},
         "card and conversation differ"),
    ],
)
def test_agent_engine_refuses_cases_it_cannot_seed(tmp_path, session, seeded, extra, words):
    from minemydinner.evaluation.memory import check_agent_case

    one = cases(case(id="bad", message="谢谢", **extra))[0]
    with pytest.raises(InputError, match=f"case bad: .*{words}"):
        check_agent_case(one)
    with pytest.raises(InputError, match="case bad"):
        agent_run(tmp_path, session, case(id="bad", message="谢谢", **extra), [agent_reply()])


def test_agent_engine_takes_the_window_edge():
    """Today 2026-12-04 at 18:00 minus 14 days: a plan saved 2026-11-21 at 12:00 is in
    the window, one saved 2026-11-20 is not."""
    from minemydinner.evaluation.memory import check_agent_case

    edge = [{"recipe_id": 1, "title": "糖醋排骨", "saved_on": "2026-11-21"}]
    check_agent_case(cases(case(id="edge", recent=edge))[0])


# ---- the agent engine with embeddings ----


def test_seeded_recipes_get_vectors_with_the_flag(tmp_path, session, seeded):
    from langgraph.store.memory import InMemoryStore
    from sqlalchemy import select

    from minemydinner.evaluation.memory import (
        RecipeVectors,
        agent_engine,
        clear_case_state,
        seed_agent_case,
    )
    from minemydinner.models import Recipe
    from tests.agentfakes import FakeEmbeddings
    from tests.test_main_engine import serialized

    embedder = FakeEmbeddings()
    factory = serialized(rollback_session_factory(session))
    client = agent_client(tmp_path, factory, ScriptedChatModel(replies=[agent_reply()]),
                          embeddings=embedder)
    graph, _ = agent_engine(factory, client)

    def seed(case_id, vectors):
        one = cases(case(id=case_id, message="谢谢"))[0]
        config = {"configurable": {"thread_id": f"seed-{case_id}"}}
        clear_case_state(factory)
        seed_agent_case(graph, factory, InMemoryStore(), one, config, vectors)
        session.expire_all()
        return [r.embedding for r in session.scalars(select(Recipe).order_by(Recipe.id))]

    assert all(vector is None for vector in seed("plain", None))
    assert embedder.embedded == []
    vectors = RecipeVectors(client)
    first = seed("a", vectors)
    assert len(first) == len(LIBRARY) and all(vector is not None for vector in first)
    # A second case with the same library reuses the vectors: no new embedding call.
    second = seed("b", vectors)
    assert all(vector is not None for vector in second)
    assert len(embedder.embedded) == len(LIBRARY)
    assert (vectors.calls, vectors.failures) == (len(LIBRARY), 0)
    clear_case_state(factory)


def test_agent_run_with_embeddings_counts_its_calls(tmp_path, session, seeded):
    from minemydinner.evaluation.memory import agent_engine, evaluate_agent
    from tests.agentfakes import FakeEmbeddings
    from tests.test_main_engine import serialized

    embedder = FakeEmbeddings()
    factory = serialized(rollback_session_factory(session))
    model = ScriptedChatModel(replies=[agent_reply()])
    # The client logs its calls with the plain factory (`LLMClient` opens `.begin()`), so the
    # records' `calls` hold them; the turn's own sessions stay serialized.
    client = agent_client(tmp_path, rollback_session_factory(session), model,
                          embeddings=embedder)
    graph, deps = agent_engine(factory, client)
    stats: dict = {}
    two = cases(case(id="a", message="谢谢"), case(id="b", message="好的"))
    [records] = evaluate_agent(graph, deps, factory, two, 1, with_embeddings=True, stats=stats)
    assert [r["case"] for r in records] == ["a", "b"]
    assert stats == {"library_embedding_calls": len(LIBRARY), "library_embeddings_failed": 0}
    # The embedding calls are counted in the case that made them.
    tasks = [[c["task"] for c in r["calls"]] for r in records]
    assert tasks[0].count("embeddings") == len(LIBRARY) and "embeddings" not in tasks[1]


def test_conditions_record_the_embeddings_flag(tmp_path, session, seeded):
    from minemydinner.evaluation.memory import DEV_CASES, run_conditions

    client = agent_client(tmp_path, rollback_session_factory(session),
                          ScriptedChatModel(replies=[agent_reply()]))
    on = run_conditions(DEV_CASES, None, client, 1, "abc", engine="agent", with_embeddings=True)
    off = run_conditions(DEV_CASES, None, client, 1, "abc", engine="agent")
    assert on["flags"] == {"with_embeddings": True}
    assert off["flags"] == {"with_embeddings": False}


def test_with_embeddings_needs_the_agent_engine(tmp_path, capsys):
    path = tmp_path / "cases_demo.yaml"
    path.write_text(yaml.safe_dump({"cases": [case(id="a")]}), encoding="utf-8")
    assert main(["--cases", str(path), "--with-embeddings"]) == 2
    assert "--with-embeddings needs --engine agent" in capsys.readouterr().err
    assert main(["--cases", str(path), "--rescore", str(tmp_path), "--with-embeddings"]) == 2
