from datetime import UTC, date, datetime, timedelta

import pytest

from minemydinner.agent.main.context import MEMORY_BLOCK_MAX_CHARS, context_block
from minemydinner.agent.main.counts import MealTarget
from minemydinner.agent.main.offered import offered_scope
from minemydinner.agent.main.tools_memory import dish_labels, listed_dishes
from minemydinner.memory.store import add_taste_preference
from minemydinner.models import Diner, MealPlan, MealPlanItem, MemoryWrite, Rating
from minemydinner.settings import get_settings, local_date
from tests.planningfakes import L, make_recipe, rule, self_diner
from tests.recipefakes import seeded  # noqa: F401


def _settled(diner_ids) -> dict:
    return {
        "diner_ids": list(diner_ids),
        "meal_rules": [],
        "guest_names": {},
        "others": 0,
        "others_answer": None,
        "headcount": len(diner_ids),
        "stated_headcount": None,
    }


def _constraints(diner_ids) -> dict:
    return {
        "diner_ids": list(diner_ids),
        "guest_rules": [],
        "unconfirmed_diners": 0,
        "headcount": len(diner_ids),
    }


def _spec(**counts) -> dict:
    return {"mode": "shopping", "soups": 0, **counts}


def _target(**counts) -> dict:
    return MealTarget(**counts).model_dump(mode="json")


def _dish(recipe) -> dict:
    return {"id": recipe.id, "title": recipe.title, "dish_type": recipe.dish_type}


@pytest.fixture
def env(session, seeded):  # noqa: F811
    class Env:
        pass

    e = Env()
    e.session = session
    e.me = self_diner(session)
    e.friend = Diner(display_name="小王", is_self=False)
    session.add(e.friend)
    session.flush()
    return e


def test_context_block_lists_plan_and_locks(env, memory_store):
    session = env.session
    rule(session, env.me.id, "allergy", allergen="crustaceans")
    added = make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    kept = make_recipe(session, "海米冬瓜", dish_type="soup", lines=[L("海米")])
    free = make_recipe(session, "番茄炒蛋", lines=[L("番茄")])
    plan = {
        "recipes": [
            {"id": r.id, "title": r.title, "dish_type": r.dish_type} for r in (added, kept, free)
        ],
        "locked": [added.id],
        "edit": {"overrides": [{"recipe_id": kept.id, "diner_key": f"diner:{env.me.id}",
                                "allergen": "crustaceans"}]},
        "spec": _spec(dishes=2, soups=1),
    }
    values = {
        "current_plan": plan,
        "meal_target": _target(dishes=2, soups=1, from_defaults=True),
        "settled_diners": _settled([env.me.id]),
        "constraints": _constraints([env.me.id]),
    }
    block = context_block(session, memory_store, values, "zh", date(2026, 12, 5))
    lines = block.splitlines()
    assert lines[0] == "Today: 2026-12-05 (Saturday)"
    assert lines[1] == "Reply locale: zh"
    assert lines[2].startswith("Request style: ")
    assert lines[3] == "Current plan:"
    assert f"- {added.id} 清炒小白菜 (vegetable dish) [locked: hand-added]" in lines
    assert f"- {kept.id} 海米冬瓜 (soup) [locked: kept against crustaceans]" in lines
    assert f"- {free.id} 番茄炒蛋 (vegetable dish)" in lines
    eats = lines.index("Who eats:")
    assert lines[eats : eats + 2] == ["Who eats:", "- Diner 1: allergy crustaceans"]


def test_context_block_shows_the_counts(env, memory_store):
    # Target 3 = 2 meat + 1 vegetable; the plan has one of each: one meat dish short.
    meat = make_recipe(env.session, "红烧肉", dish_type="meat dish", lines=[L("五花肉")])
    veg = make_recipe(env.session, "清炒小白菜", lines=[L("小白菜")])
    target = MealTarget(
        dishes=3, meat_dishes=2, meat_bound="exact", vegetable_dishes=1,
        vegetable_bound="exact", from_defaults=False,
    ).model_dump(mode="json")
    values = {
        "current_plan": {
            "recipes": [_dish(meat), _dish(veg)], "locked": [], "spec": _spec(dishes=2)
        },
        "meal_target": target,
    }
    lines = context_block(env.session, memory_store, values, "zh", date(2026, 12, 5)).splitlines()
    counts = (
        "Counts: target dishes 3, meat_dishes 2 (exact), vegetable_dishes 1 (exact); "
        "present dishes 2, meat_dishes 1, vegetable_dishes 1; gaps dishes 1, meat_dishes 1"
    )
    # The counts line follows the plan's dishes, before who eats.
    assert lines[4:8] == [
        f"- {meat.id} 红烧肉 (meat dish)",
        f"- {veg.id} 清炒小白菜 (vegetable dish)",
        counts,
        "Who eats:",
    ]


def test_context_block_marks_defaults(env, memory_store):
    # The default target (2 dishes and a soup) against three vegetable dishes and a soup.
    dishes = [make_recipe(env.session, f"素菜{n}", lines=[L("小白菜")]) for n in range(3)]
    soup = make_recipe(env.session, "冬瓜汤", dish_type="soup", lines=[L("冬瓜")])
    values = {
        "current_plan": {
            "recipes": [_dish(r) for r in (*dishes, soup)],
            "locked": [],
            "spec": _spec(dishes=2, soups=1),
        },
        "meal_target": _target(dishes=2, soups=1, from_defaults=True),
    }
    block = context_block(env.session, memory_store, values, "en", date(2026, 12, 5))
    assert (
        "Counts: target dishes 2, soups 1 (from the default table); present dishes 3, soups 1, "
        "vegetable_dishes 3; surplus dishes 1, vegetable_dishes 1"
    ) in block.splitlines()


def test_context_block_without_plan_or_diners(env, memory_store):
    block = context_block(env.session, memory_store, {}, "en", date(2026, 12, 5))
    assert block.splitlines()[3:7] == ["Current plan:", "none", "Who eats:", "not settled"]


def test_context_block_uses_labels_not_names(env, memory_store):
    ids = [env.me.id, env.friend.id]
    values = {
        "settled_diners": _settled(ids),
        "constraints": _constraints(ids),
        "diner_labels": {
            "labels": {f"diner:{env.me.id}": "Diner 1", f"diner:{env.friend.id}": "Diner 2"},
            "names": {},
        },
    }
    block = context_block(env.session, memory_store, values, "zh", date(2026, 12, 5))
    assert "Diner 2" in block
    assert "小王" not in block


# ---- memory in the block ----

TODAY = date(2026, 12, 5)


def _block(env, store, values=None) -> list[str]:
    return context_block(env.session, store, values or {}, "en", TODAY).splitlines()


def _put_note(store, recipe_id: int, key: str, text: str, minutes: int) -> None:
    created = datetime(2026, 12, 1, tzinfo=UTC) + timedelta(minutes=minutes)
    store.put(
        ("recipe_notes", str(recipe_id)),
        key,
        {"text": text, "created_at": created.isoformat(), "source": "chat", "write_id": None},
    )


def _saved_plan(session, recipes, days_ago: int) -> MealPlan:
    plan = MealPlan(
        thread_id="t", constraints={}, confirmed_at=datetime.now(UTC) - timedelta(days=days_ago)
    )
    session.add(plan)
    session.flush()
    for recipe in recipes:
        session.add(MealPlanItem(plan_id=plan.id, recipe_id=recipe.id, recipe_title=recipe.title))
    session.flush()
    return plan


def _offer(session, thread_id: str, allergen: str) -> None:
    session.add(
        MemoryWrite(
            thread_id=thread_id, user_index=0, message="m", locale="en", prompt_version="main_v4",
            model="m", extraction=[],
            decisions=[{"kind": "allergy", "state": "offered", "target": "allergen",
                        "allergen": allergen, "call_id": "c1"}],
        )
    )
    session.flush()


def test_block_shows_my_rules_without_settled_diners(env, memory_store):
    assert "My rules: none" in _block(env, memory_store)
    rule(env.session, env.me.id, "allergy", allergen="peanut")
    rule(env.session, env.me.id, "dietary restriction", text="no pork")
    lines = _block(env, memory_store)
    assert "My rules: allergy peanut; dietary restriction no pork" in lines
    assert "Who eats:" in lines and "not settled" in lines


def test_block_marks_offered_allergy(env, memory_store):
    rule(env.session, env.me.id, "allergy", allergen="crustaceans")
    _offer(env.session, "thread-1", "peanut")
    with offered_scope("thread-1"):
        lines = _block(env, memory_store)
    assert (
        "My rules: allergy crustaceans; allergy peanut (offered, not yet confirmed)" in lines
    )
    # Another thread's offer, and no scope at all, show nothing.
    assert "My rules: allergy crustaceans" in _block(env, memory_store)
    with offered_scope("thread-2"):
        assert "My rules: allergy crustaceans" in _block(env, memory_store)


def test_block_lists_preferences_with_keys(env, memory_store):
    assert "Preferences: none" in _block(env, memory_store)
    first = add_taste_preference(memory_store, "likes spicy food", None)
    second = add_taste_preference(memory_store, "no cilantro", None)
    lines = _block(env, memory_store)
    at = lines.index("Preferences:")
    assert set(lines[at + 1 : at + 3]) == {
        f"- {first.key}: likes spicy food",
        f"- {second.key}: no cilantro",
    }


def test_block_lists_recent_dishes_with_dates(env, memory_store):
    assert "Recent saved dishes: none" in _block(env, memory_store)
    dish = make_recipe(env.session, "红烧肉", dish_type="meat dish", lines=[L("五花肉")])
    plan = _saved_plan(env.session, [dish], days_ago=1)
    saved = local_date(plan.confirmed_at, get_settings()).isoformat()
    lines = _block(env, memory_store)
    at = lines.index("Recent saved dishes:")
    assert lines[at + 1] == f"- {dish.id} 红烧肉 (saved {saved})"


def test_block_labels_notes_like_the_tools(env, memory_store):
    session = env.session
    in_plan = make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    saved = make_recipe(session, "红烧肉", dish_type="meat dish", lines=[L("五花肉")])
    both = make_recipe(session, "番茄炒蛋", lines=[L("番茄")])
    _saved_plan(session, [saved, both], days_ago=1)
    _put_note(memory_store, saved.id, "k-a", "less sugar", minutes=1)
    _put_note(memory_store, saved.id, "k-b", "too salty", minutes=2)
    _put_note(memory_store, in_plan.id, "k-c", "more garlic", minutes=3)
    _put_note(memory_store, both.id, "k-d", "add scallion", minutes=4)
    values = {
        "current_plan": {
            "recipes": [_dish(in_plan), _dish(both)], "locked": [], "spec": _spec(dishes=2)
        },
        "meal_target": _target(dishes=2, from_defaults=True),
    }
    lines = _block(env, memory_store, values)
    at = lines.index("Notes:")
    # The current plan's dishes come first, then the recent ones; labels run on across them.
    assert lines[at + 1 : at + 4] == [
        f"- {in_plan.id} 清炒小白菜: n1 more garlic",
        f"- {both.id} 番茄炒蛋: n2 add scallion",
        f"- {saved.id} 红烧肉: n3 too salty; n4 less sugar",
    ]
    # The same labels as the ones the tools resolve.
    labelled = dish_labels(memory_store, listed_dishes(session, values))
    for notes in labelled.values():
        for note in notes:
            assert f"{note.label} {note.text}" in "\n".join(lines)
    assert [n.label for n in labelled[saved.id]] == ["n3", "n4"]


def test_block_picks_up_a_note_added_since_the_last_block(env, memory_store):
    dish = make_recipe(env.session, "清炒小白菜", lines=[L("小白菜")])
    values = {
        "current_plan": {"recipes": [_dish(dish)], "locked": [], "spec": _spec(dishes=1)},
        "meal_target": _target(dishes=1, from_defaults=True),
    }
    assert "Notes: none" in _block(env, memory_store, values)
    _put_note(memory_store, dish.id, "k-new", "more garlic", minutes=1)
    assert f"- {dish.id} 清炒小白菜: n1 more garlic" in _block(env, memory_store, values)


def test_block_cuts_notes_first(env, memory_store):
    session = env.session
    dishes = [make_recipe(session, f"素菜{n}", lines=[L("小白菜")]) for n in range(12)]
    for dish in dishes:
        for number in range(5):
            _put_note(memory_store, dish.id, f"{dish.id}-{number}", "x" * 150 + str(number),
                      minutes=number)
    for number in range(5):
        add_taste_preference(memory_store, f"preference {number}", None)
    values = {
        "current_plan": {
            "recipes": [_dish(d) for d in dishes], "locked": [], "spec": _spec(dishes=12)
        },
        "meal_target": _target(dishes=12, from_defaults=True),
    }
    lines = _block(env, memory_store, values)
    block = "\n".join(lines)
    labels = dish_labels(memory_store, listed_dishes(session, values))
    start = next(i for i, x in enumerate(lines) if x.startswith("My rules:"))
    memory = "\n".join(lines[start:])
    assert len(memory) <= MEMORY_BLOCK_MAX_CHARS
    shown = [line for line in lines if line.startswith("- ") and ": n" in line]
    assert 0 < len(shown) < 12
    left = next(line for line in lines if line.endswith("notes left out)"))
    assert left == f"(… {60 - 5 * len(shown)} notes left out)"
    assert len(shown) * 5 + int(left.split()[1]) == 60
    assert not any("preferences left out" in line for line in lines)
    assert sum(line.startswith("- ") and "preference " in line for line in lines) == 5
    # Shown lines keep the labels the tools give the same dishes.
    for line, dish in zip(shown, dishes, strict=False):
        assert f"{labels[dish.id][0].label} " in line


def test_block_cuts_every_note_when_one_line_is_too_long(env, memory_store):
    dish = make_recipe(env.session, "清炒小白菜", lines=[L("小白菜")])
    for number in range(5):
        _put_note(memory_store, dish.id, f"k{number}", "y" * 1300, minutes=number)
    add_taste_preference(memory_store, "likes spicy food", None)
    values = {
        "current_plan": {"recipes": [_dish(dish)], "locked": [], "spec": _spec(dishes=1)},
        "meal_target": _target(dishes=1, from_defaults=True),
    }
    lines = _block(env, memory_store, values)
    at = lines.index("Notes:")
    assert lines[at:] == ["Notes:", "(… 5 notes left out)"]
    assert not any("preferences left out" in line for line in lines)
    assert any(line.endswith("likes spicy food") for line in lines)


def test_block_has_no_store_keys(env, memory_store):
    dish = make_recipe(env.session, "清炒小白菜", lines=[L("小白菜")])
    _put_note(memory_store, dish.id, "secret-note-key", "more garlic", minutes=1)
    values = {
        "current_plan": {"recipes": [_dish(dish)], "locked": [], "spec": _spec(dishes=1)},
        "meal_target": _target(dishes=1, from_defaults=True),
    }
    assert "secret-note-key" not in "\n".join(_block(env, memory_store, values))


def _rated_values(env):
    """A plan of two dishes, both also in a saved plan of yesterday."""
    session = env.session
    liked = make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    plain = make_recipe(session, "冬瓜汤", dish_type="soup", lines=[L("冬瓜")])
    saved = _saved_plan(session, [liked, plain], days_ago=1)
    values = {
        "current_plan": {
            "recipes": [_dish(liked), _dish(plain)],
            "locked": [liked.id],
            "spec": _spec(dishes=1, soups=1),
        },
        "meal_target": _target(dishes=1, soups=1, from_defaults=True),
    }
    return liked, plain, saved.confirmed_at, values


def test_context_plan_and_recent_lines_show_rating(env, memory_store):
    liked, plain, saved_at, values = _rated_values(env)
    env.session.add(Rating(recipe_id=liked.id, score=5))
    env.session.flush()
    day = local_date(saved_at, get_settings()).isoformat()
    lines = _block(env, memory_store, values)
    assert f"- {liked.id} 清炒小白菜 (vegetable dish, rated 5) [locked: hand-added]" in lines
    assert f"- {liked.id} 清炒小白菜 (saved {day}, rated 5)" in lines
    assert f"- {plain.id} 冬瓜汤 (soup)" in lines
    assert f"- {plain.id} 冬瓜汤 (saved {day})" in lines


def test_context_unrated_lines_unchanged(env, memory_store):
    liked, plain, saved_at, values = _rated_values(env)
    day = local_date(saved_at, get_settings()).isoformat()
    lines = _block(env, memory_store, values)
    assert f"- {liked.id} 清炒小白菜 (vegetable dish) [locked: hand-added]" in lines
    assert f"- {liked.id} 清炒小白菜 (saved {day})" in lines
    assert not any("rated" in line for line in lines)
