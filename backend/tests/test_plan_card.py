from sqlalchemy import select

from minemydinner.agent.plan_card import build_dishes_card, card_base
from minemydinner.models import Diner
from minemydinner.planning.context import MealConstraints, load_planning_context
from tests.agentfakes import final_proposal
from tests.recipefakes import seeded  # noqa: F401
from tests.test_agent_graph import graph_env, meat, plan, veg  # noqa: F401


def _state(session, current: dict) -> dict:
    """A state shaped like the graph's, built from a plan the graph presented."""
    self_id = session.scalar(select(Diner.id).where(Diner.is_self))
    return {
        "defaults_used": current["defaults_used"],
        "spec": current["spec"],
        "constraints": {
            "headcount": current["headcount"],
            "diner_ids": [self_id] if self_id else [],
            "unconfirmed_diners": current["others"],
        },
        "search_notes": {
            "left_out_unknown_allergens": current["left_out_unknown_allergens"],
            "left_out_details": current["left_out_details"],
            "semantic_paused": current["semantic_paused"],
        },
    }


def _ctx(session, state: dict):
    return load_planning_context(
        session, MealConstraints(diner_ids=tuple(state["constraints"]["diner_ids"]))
    )


def test_build_dishes_card_matches_present_plan_shape(graph_env, veg, meat):  # noqa: F811
    session = graph_env.session
    parse = {"dishes": 2, "meat_dishes": 1, "vegetable_dishes": 1, "mode": "shopping"}
    out = plan(graph_env, "dinner", parse=parse, replies=[final_proposal([veg.id, meat.id])])
    current = out["current_plan"]
    assert current["passed"] and current["unmet"] == []
    state = _state(session, current)
    base = card_base(state, session)
    card = build_dishes_card(
        session,
        _ctx(session, state),
        recipe_ids=[veg.id, meat.id],
        validation={"passed": True, "warnings": current["warnings"], "violations": []},
        base=base,
        locale="en",
    )
    # present_plan adds the (empty) locks of a model plan and the request the card was built
    # from (plan 3b-1b spec 5.5); the builder does not.
    assert current["locked"] == [] and current["request"] == out["request"]
    assert card == {k: v for k, v in current.items() if k not in ("locked", "request")}


def test_build_dishes_card_failed_validation_lists_unmet(graph_env, veg):  # noqa: F811
    session = graph_env.session
    out = plan(graph_env, "dinner", replies=[final_proposal([veg.id])])
    state = _state(session, out["current_plan"])
    violation = {"code": "H4", "recipe_id": veg.id, "detail": {
        "required": {"dishes": 2, "meat_dishes": 1, "vegetable_dishes": 1},
        "present": {"vegetable dish": 1},
        "ranges": {"meat_dishes": [1, 1], "vegetable_dishes": [1, 1]},
    }}
    card = build_dishes_card(
        session,
        _ctx(session, state),
        recipe_ids=[veg.id],
        validation={"passed": False, "warnings": [], "violations": [violation]},
        base=card_base(state, session),
        locale="en",
    )
    assert card["passed"] is False
    assert [u["code"] for u in card["unmet"]] == ["H4"]
    assert card["unmet"][0]["recipe_id"] == veg.id
    assert card["next_actions"]


# ---- plan 3b-3a Task 3: the reader's avoid categories (spec 5.3) ----


def _meat_ids(session) -> set[int]:
    from minemydinner.models import Ingredient

    ids = set(session.scalars(select(Ingredient.id).where(Ingredient.category == "meat")))
    ids |= set(session.scalars(select(Ingredient.id).where(Ingredient.parent_id.in_(ids))))
    return ids


def test_avoid_group_category_builds_category_rules(session, seeded):  # noqa: F811
    from minemydinner.agent.plan_card import meal_rules

    meat = _meat_ids(session)
    assert meat
    # "红肉" is no group word and no dictionary entry: the stated category alone makes it a
    # whole kind of food.
    rules = meal_rules(session, ["红肉"], {"红肉": "meat"})
    assert {r.ingredient_id for r in rules} == meat
    assert all(r.diner_key == "meal" and r.text is None for r in rules)
    assert meal_rules(session, ["肉"], {"肉": "meat"}) == rules


def test_unknown_avoid_category_falls_back(session, seeded):  # noqa: F811
    """Review Focus 5: a category outside CATEGORIES is ignored; the word is matched as one
    food, as with no category."""
    from minemydinner.agent.plan_card import meal_rules

    rules = meal_rules(session, ["红肉"], {"红肉": "red meat"})
    assert [(r.ingredient_id, r.text) for r in rules] == [(None, "红肉")]
    assert meal_rules(session, ["红肉"], {}) == rules


def test_group_word_without_a_category_is_one_food(session, seeded):  # noqa: F811
    """Plan 3b-3a Task 8: meal_rules no longer falls back to a map of group words. A group word
    covers its category only when one is given (the reader and the parse state it); without
    one it is matched as one food."""
    from minemydinner.agent.plan_card import meal_rules

    assert [(r.ingredient_id, r.text) for r in meal_rules(session, ["肉"], {})] == [(None, "肉")]
    assert {r.ingredient_id for r in meal_rules(session, ["肉"], {"肉": "meat"})} == _meat_ids(session)


def test_with_meal_avoid_merges_categories_across_turns(session, seeded):  # noqa: F811
    from minemydinner.agent.plan_card import with_meal_avoid

    base = {"diner_ids": [], "guest_rules": [], "unconfirmed_diners": 0, "headcount": 1}
    first = with_meal_avoid(session, base, ["红肉", "香菜"], {"红肉": "meat"})
    assert first["meal_avoid_categories"] == {"红肉": "meat"}
    meat = _meat_ids(session)
    # A reading that states no category keeps the stored one.
    again = with_meal_avoid(session, first, ["红肉"], {})
    assert again["meal_avoid_categories"] == {"红肉": "meat"}
    assert {r["ingredient_id"] for r in again["guest_rules"]} == meat
    # A stated category replaces the stored one; an unknown one is not stored.
    seafood = with_meal_avoid(session, first, ["红肉"], {"红肉": "seafood"})
    assert seafood["meal_avoid_categories"] == {"红肉": "seafood"}
    kept = with_meal_avoid(session, first, ["红肉"], {"红肉": "red meat"})
    assert kept["meal_avoid_categories"] == {"红肉": "meat"}


def test_withdrawn_avoid_word_drops_its_category(session, seeded):  # noqa: F811
    from minemydinner.agent.plan_card import with_meal_avoid

    base = {"diner_ids": [], "guest_rules": [], "unconfirmed_diners": 0, "headcount": 1}
    first = with_meal_avoid(session, base, ["红肉", "香菜"], {"红肉": "meat"})
    later = with_meal_avoid(session, first, ["香菜"], {})
    assert later["meal_avoid_categories"] == {}
    assert later["meal_avoid"] == ["香菜"]
    # Said again with no category, the word is one food: its old category is gone.
    back = with_meal_avoid(session, later, ["红肉"], {})
    assert [(r["ingredient_id"], r["text"]) for r in back["guest_rules"]] == [(None, "红肉")]


def test_parsed_categories_come_from_the_parses_avoid_groups(session, seeded):  # noqa: F811
    """Plan 3b-3b Task 3: the parse states each group word's category; code keeps those whose
    word is in `meal_avoid` (the category check stays in `with_meal_avoid`)."""
    from minemydinner.agent.plan_card import parsed_categories
    from minemydinner.agent.request import ParsedRequest

    parsed = ParsedRequest(
        meal_avoid=["肉", " 海鲜 ", "香菜"],
        avoid_groups=[
            {"word": "肉", "category": "meat"},
            {"word": "海鲜", "category": "seafood"},
            {"word": "鱼", "category": "seafood"},
        ],
    )
    assert parsed_categories(parsed) == {"肉": "meat", "海鲜": "seafood"}
    assert parsed_categories(ParsedRequest(meal_avoid=["肉"])) == {}


def test_unmatched_avoid_words(session, seeded):  # noqa: F811
    """A `meal_avoid` word is unmatched when it has no valid category from the parse and
    matches no dictionary entry; a word with a category or an entry is matched."""
    from minemydinner.agent.plan_card import unmatched_avoid_words
    from minemydinner.agent.request import ParsedRequest

    parsed = ParsedRequest(
        meal_avoid=["内脏", "牛肉", "红肉", "海鲜", "宵夜", "香菜"],
        avoid_groups=[
            {"word": "红肉", "category": "meat"},
            {"word": "宵夜", "category": "not a category"},
        ],
    )
    assert unmatched_avoid_words(session, parsed) == ["内脏", "海鲜", "宵夜"]
    assert unmatched_avoid_words(session, ParsedRequest()) == []


def test_unmatched_words_of_the_meals_text_rules():
    from minemydinner.agent.plan_card import text_rule_words

    constraints = {
        "guest_rules": [
            {"diner_key": "meal", "ingredient_id": None, "text": "内脏"},
            {"diner_key": "meal", "ingredient_id": 5, "text": None},
            {"diner_key": "diner:3", "ingredient_id": None, "text": "香菜"},
        ]
    }
    assert text_rule_words(constraints) == ["内脏"]
    assert text_rule_words({}) == []


# ---- a category is ignored for a word that is one dictionary food (spec 5.3 fact check) ----


def _vegetable_ids(session) -> set[int]:
    from minemydinner.models import Ingredient

    return set(session.scalars(select(Ingredient.id).where(Ingredient.category == "vegetable")))


def test_category_ignored_for_a_single_dictionary_food(session, seeded):  # noqa: F811
    from minemydinner.agent.plan_card import with_meal_avoid
    from minemydinner.extraction.normalize import match_ingredient

    base = {"diner_ids": [], "guest_rules": [], "unconfirmed_diners": 0, "headcount": 1}
    celery = match_ingredient(session, "芹菜")
    assert celery is not None
    out = with_meal_avoid(session, base, ["芹菜"], {"芹菜": "vegetable"})
    assert "芹菜" not in out["meal_avoid_categories"]
    assert [r["ingredient_id"] for r in out["guest_rules"]] == [celery.id]
    assert len(_vegetable_ids(session)) > 1


def test_category_kept_for_a_group_word(session, seeded):  # noqa: F811
    from minemydinner.agent.plan_card import with_meal_avoid

    base = {"diner_ids": [], "guest_rules": [], "unconfirmed_diners": 0, "headcount": 1}
    out = with_meal_avoid(session, base, ["肉"], {"肉": "meat"})
    assert out["meal_avoid_categories"] == {"肉": "meat"}
    assert {r["ingredient_id"] for r in out["guest_rules"]} == _meat_ids(session)


def test_stored_category_dropped_for_a_single_food(session, seeded):  # noqa: F811
    from minemydinner.agent.plan_card import meal_rules, with_meal_avoid
    from minemydinner.extraction.normalize import match_ingredient

    base = {"diner_ids": [], "guest_rules": [], "unconfirmed_diners": 0, "headcount": 1}
    earlier = {**base, "meal_avoid_categories": {"白菜": "vegetable"}}
    out = with_meal_avoid(session, earlier, ["白菜"], {})
    assert out["meal_avoid_categories"] == {}
    cabbage = match_ingredient(session, "白菜")
    assert cabbage is not None
    assert [r["ingredient_id"] for r in out["guest_rules"]] == [cabbage.id]
    # meal_rules alone ignores a category passed for one food too.
    assert [r.ingredient_id for r in meal_rules(session, ["白菜"], {"白菜": "vegetable"})] == [
        cabbage.id
    ]


def test_card_carries_the_others_answer(graph_env, veg, meat):  # noqa: F811
    session = graph_env.session
    out = plan(graph_env, "dinner", replies=[final_proposal([veg.id, meat.id])])
    state = _state(session, out["current_plan"])
    assert card_base(state, session)["others_answer"] is None
    self_id = state["constraints"]["diner_ids"][0]
    for answer in ("none", "unsure"):
        state["settled_diners"] = {
            "diner_ids": [self_id], "others": 2, "others_answer": answer, "guest_names": {},
        }
        base = card_base(state, session)
        assert base["others"] == 2 and base["others_answer"] == answer
