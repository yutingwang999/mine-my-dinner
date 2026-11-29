from minemydinner.planning.shopping import (
    GROUP_ORDER,
    ListItem,
    ShoppingDraft,
    build_list,
    carry_over,
    group_of,
)
from tests.planningfakes import L, ctx_for, make_recipe, not_always_in_stock, stock
from tests.recipefakes import by_zh, seeded  # noqa: F401


def fill(recipe, line_name, **fields):
    """Set fields on the recipe line with this name."""
    line = next(row for row in recipe.ingredients if row.name == line_name)
    for key, value in fields.items():
        setattr(line, key, value)
    return line


def build(session, recipes, headcount=2):
    ids = [r if isinstance(r, int) else r.id for r in recipes]
    return build_list(session, ctx_for(session), ids, headcount)


def test_missing_line_listed_with_stated_amount(session, seeded):
    r = make_recipe(session, "葱爆羊肉", lines=[L("羊肉", role="main")])
    fill(r, "羊肉", name="羊肉片", raw="羊肉片 300克", amount=300, unit="g", amount_type="exact")
    draft = build(session, [r])
    assert len(draft.items) == 1
    item = draft.items[0]
    assert item.group == "meat"
    assert item.key == f"i:{by_zh(session, '羊肉').id}"
    assert item.parts[0].amount == 300
    assert item.parts[0].unit == "g"
    assert item.parts[0].title == "葱爆羊肉"
    assert item.shortfall is None
    assert draft.removed_keys == []


def test_same_ingredient_merged_across_dishes(session, seeded):
    a = make_recipe(session, "葱烧豆腐", lines=[L("大葱")])
    b = make_recipe(session, "葱油面", lines=[L("大葱")])
    fill(a, "大葱", amount=1, unit="stalk", amount_type="count", raw="大葱 1根")
    fill(b, "大葱", amount=None, amount_type="vague", raw="大葱 少许")
    draft = build(session, [a, b])
    assert len(draft.items) == 1
    item = draft.items[0]
    assert item.key == f"i:{by_zh(session, '大葱').id}"
    assert [p.recipe_id for p in item.parts] == [a.id, b.id]
    assert item.parts[0].amount == 1 and item.parts[0].unit == "stalk"
    assert item.parts[1].text == "大葱 少许"
    assert item.parts[1].amount is None


def test_in_stock_not_enough_exact(session, seeded):
    a = make_recipe(session, "蛋炒饭", lines=[L("鸡蛋")])
    b = make_recipe(session, "蛋汤", lines=[L("鸡蛋")])
    fill(a, "鸡蛋", amount=2, unit="piece", amount_type="count")
    fill(b, "鸡蛋", amount=1, unit="piece", amount_type="count")
    stock(session, "鸡蛋", count=2)
    draft = build(session, [a, b])
    assert len(draft.items) == 1
    item = draft.items[0]
    assert item.shortfall.amount == 1
    assert item.shortfall.unit == "piece"
    assert item.shortfall.have == 2
    assert [p.amount for p in item.parts] == [2, 1]


def test_in_stock_enough_not_listed(session, seeded):
    a = make_recipe(session, "蛋炒饭", lines=[L("鸡蛋")])
    b = make_recipe(session, "蛋汤", lines=[L("鸡蛋")])
    fill(a, "鸡蛋", amount=2, unit="piece", amount_type="count")
    fill(b, "鸡蛋", amount=1, unit="piece", amount_type="count")
    stock(session, "鸡蛋", count=5)
    assert build(session, [a, b]).items == []


def test_mixed_units_no_shortfall(session, seeded):
    a = make_recipe(session, "红烧肉", lines=[L("五花肉", role="main")])
    b = make_recipe(session, "肉包", lines=[L("五花肉", role="main")])
    fill(a, "五花肉", amount=200, unit="g", amount_type="exact")
    fill(b, "五花肉", amount=2, unit="piece", amount_type="count")
    row = stock(session, "五花肉", grams=100)
    draft = build(session, [a, b])
    assert len(draft.items) == 1
    item = draft.items[0]
    assert item.shortfall.unit == "g"
    assert item.shortfall.amount == 100
    assert len(item.parts) == 2
    assert [p.in_sum for p in item.parts] == [True, False]
    # Not in stock at all: listed as missing, no shortfall.
    row.grams = 0
    session.flush()
    draft = build(session, [a, b])
    assert len(draft.items) == 1
    assert draft.items[0].shortfall is None
    assert len(draft.items[0].parts) == 2
    assert not any(p.in_sum for p in draft.items[0].parts)


def test_vague_amount_in_stock_not_listed(session, seeded):
    r = make_recipe(session, "拌菜", lines=[L("香菜")])
    stock(session, "香菜", level="low")
    assert build(session, [r]).items == []


def test_spoon_line_shows_raw(session, seeded):
    r = make_recipe(session, "面饼", lines=[L("面粉", role="main")])
    fill(r, "面粉", amount_type="spoon", raw="面粉 1大碗")
    item = build(session, [r]).items[0]
    assert item.parts[0].text == "面粉 1大碗"
    assert item.parts[0].amount is None


def test_choice_group_is_one_either_line(session, seeded):
    r = make_recipe(session, "炒蛋", lines=[L("葱", choice_group=1), L("洋葱", choice_group=1)])
    draft = build(session, [r])
    assert len(draft.items) == 1
    item = draft.items[0]
    assert item.key == f"c:{r.id}:1"
    assert item.names == ["葱", "洋葱"]
    assert item.group == "vegetable"
    stock(session, "洋葱", count=1)
    assert build(session, [r]).items == []


def test_optional_line_not_listed(session, seeded):
    r = make_recipe(session, "拌菜", lines=[L("香菜", optional=True)])
    assert build(session, [r]).items == []


def test_unrecognized_grouped_last(session, seeded):
    not_always_in_stock(session, "酱油")
    r = make_recipe(
        session,
        "杂烩",
        lines=[L("纸巾", linked=False), L("酱油", role="seasoning"), L("香菜")],
    )
    draft = build(session, [r])
    assert [i.group for i in draft.items] == ["vegetable", "seasoning", "unrecognized"]
    assert draft.items[-1].key == "n:纸巾"


def test_groups_follow_category_order(session, seeded):
    not_always_in_stock(session, "酱油")
    a = make_recipe(session, "甲", lines=[L("酱油", role="seasoning"), L("五花肉", role="main")])
    b = make_recipe(session, "乙", lines=[L("香菜"), L("大葱"), L("羊肉", role="main")])
    draft = build(session, [a, b])
    assert [i.group for i in draft.items] == [
        "vegetable",
        "vegetable",
        "meat",
        "meat",
        "seasoning",
    ]
    assert [i.names[0] for i in draft.items] == ["香菜", "大葱", "五花肉", "羊肉", "酱油"]


def test_servings_notes(session, seeded):
    a = make_recipe(session, "甲", lines=[L("香菜")], servings=2)
    b = make_recipe(session, "乙", lines=[L("香菜")], servings=None)
    c = make_recipe(session, "丙", lines=[L("香菜")], servings=4)
    notes = build(session, [a, b, c], headcount=4).servings_notes
    assert len(notes) == 1
    assert (notes[0].recipe_id, notes[0].title, notes[0].servings, notes[0].headcount) == (
        a.id,
        "甲",
        2,
        4,
    )


def test_nothing_missing_gives_empty_list(session, seeded):
    r = make_recipe(session, "拌菜", lines=[L("香菜")])
    stock(session, "香菜", level="plenty")
    assert build(session, [r]).items == []


def test_list_skips_deleted_recipe(session, seeded):
    r = make_recipe(session, "拌菜", lines=[L("香菜")])
    draft = build(session, [999999, r])
    assert len(draft.items) == 1


def test_no_amount_invented(session, seeded):
    a = make_recipe(session, "甲", lines=[L("五花肉", role="main"), L("香菜"), L("鸡蛋")])
    b = make_recipe(session, "乙", lines=[L("五花肉", role="main"), L("香菜"), L("鸡蛋")])
    fill(a, "五花肉", amount=200, unit="g", amount_type="exact")
    fill(b, "五花肉", amount=300, unit="g", amount_type="exact")
    fill(a, "鸡蛋", amount=2, unit="piece", amount_type="count")
    fill(b, "鸡蛋", amount=1, unit="piece", amount_type="count")
    fill(a, "香菜", amount=1, unit="stalk", amount_type="vague", raw="香菜 少许")
    stock(session, "五花肉", grams=150)
    stock(session, "鸡蛋", count=1)
    draft = build(session, [a, b])
    assert draft.items
    stated = {
        r.id: {line.amount for line in r.ingredients if line.amount is not None} for r in (a, b)
    }
    for item in draft.items:
        for part in item.parts:
            assert part.amount is None or part.amount in stated[part.recipe_id]
        if item.shortfall is not None:
            assert item.shortfall.amount == sum(p.amount for p in item.parts if p.in_sum) - item.shortfall.have


def item(key, group="vegetable", names=None, **fields):
    return ListItem(key=key, group=group, names=names or [key], parts=[], shortfall=None, **fields)


def test_carry_over_keeps_user_work():
    old = ShoppingDraft(
        items=[
            item("i:1", note="two bunches", edited=True),
            item("i:3", note="gone"),
            item("u:abc", group="meat", names=["tofu"], added=True),
        ],
        removed_keys=["i:2", "i:9"],
        servings_notes=[],
    )
    new = ShoppingDraft(
        items=[
            item("i:1"),
            item("i:2"),
            item("i:4", group="meat"),
            item("i:5", group="seasoning"),
        ],
        removed_keys=[],
        servings_notes=[],
    )
    out = carry_over(old, new)
    assert [i.key for i in out.items] == ["i:1", "i:4", "u:abc", "i:5"]
    assert out.removed_keys == ["i:2"]
    first = out.items[0]
    assert first.note == "two bunches" and first.edited is True
    assert all(i.note is None for i in out.items[1:])
    assert out.items[2].added is True


def test_group_of_uses_dictionary(session, seeded):
    assert group_of(session, "香菜") == "vegetable"
    by_zh(session, "香菜").user_aliases_zh = ["芫荽叶"]
    session.flush()
    assert group_of(session, "芫荽叶") == "vegetable"
    assert group_of(session, "纸巾") == "other"


def test_group_order_ends_with_unrecognized():
    assert GROUP_ORDER[-1] == "unrecognized"
    assert GROUP_ORDER.index("other") < GROUP_ORDER.index("unrecognized")



def test_choice_line_never_makes_a_shortfall(session, seeded):
    r = make_recipe(
        session, "甲", lines=[L("鸡蛋", choice_group=1), L("洋葱", choice_group=1)]
    )
    fill(r, "鸡蛋", amount=3, unit="piece", amount_type="count")
    stock(session, "鸡蛋", count=1)
    stock(session, "洋葱", count=1)
    assert build(session, [r]).items == []


def test_choice_line_not_summed_with_plain_lines(session, seeded):
    a = make_recipe(
        session, "甲", lines=[L("鸡蛋", choice_group=1), L("洋葱", choice_group=1)]
    )
    b = make_recipe(session, "乙", lines=[L("鸡蛋")])
    fill(a, "鸡蛋", amount=2, unit="piece", amount_type="count")
    fill(b, "鸡蛋", amount=1, unit="piece", amount_type="count")
    stock(session, "鸡蛋", count=2)
    assert build(session, [a, b]).items == []


def test_missing_decided_over_all_lines_of_an_ingredient(session, seeded):
    a = make_recipe(session, "甲", lines=[L("香菜", role="seasoning")])
    b = make_recipe(session, "乙", lines=[L("香菜")])
    fill(a, "香菜", amount=1, unit="piece", amount_type="count")
    fill(b, "香菜", amount=1, unit="piece", amount_type="count")
    stock(session, "香菜", count=0)
    draft = build(session, [a, b])
    assert len(draft.items) == 1
    assert draft.items[0].shortfall is None
    assert not any(p.in_sum for p in draft.items[0].parts)


def test_parent_zero_count_with_held_child_gives_no_shortfall(session, seeded):
    r = make_recipe(session, "甲", lines=[L("猪肉", role="main")])
    fill(r, "猪肉", amount=2, unit="piece", amount_type="count")
    stock(session, "猪肉", count=0)
    stock(session, "五花肉", level="plenty")
    assert build(session, [r]).items == []
