"""The main agent's own tool argument schemas (A1): copies of the workflow parser's
`ParsedRequest` with its nested models (agent/request.py) and of the follow-up reader's
`ReadConditions` (agent/follow_up.py). The main agent owns them so a later change to one side
never moves the other's schema or version. They differ where the main agent keeps one entry per
job (tests/test_main_schemas.py):

- `self_rules` takes only diet words; the user's own allergies and avoided foods go to the
  memory tools.
- `ReadConditions` has no `any_mix`; the split is relaxed with `change_counts`.
- An allergen outside the fixed list is kept as an avoided food, where the workflow drops it.
- `make_plan`'s `PlanRequest` adds `favourites`."""

from typing import Literal

from pydantic import BaseModel, Field, model_validator
from pydantic.json_schema import SkipJsonSchema

from minemydinner.constants import ALLERGENS, CATEGORIES

# Copies of `planning.composition.Bound` and `agent.request.CountField`.
Bound = Literal["exact", "at_least", "at_most"]
CountField = Literal[
    "dishes", "soups", "meat_dishes", "vegetable_dishes", "staples", "desserts", "snacks"
]


class AvoidItem(BaseModel):
    """A named ingredient or ingredient group a person avoids."""

    name: str = Field(
        min_length=1, max_length=40, description="The ingredient or group as the user said it."
    )
    kind: Literal["restriction", "dislike"] = Field(
        description=(
            "restriction for doesn't eat, can't eat, or an allergy outside the allergen list; "
            "dislike for doesn't like."
        )
    )


_DIET_WORDS = "Diet words as said (\"吃素\", \"vegetarian\", \"vegan\"), never in avoid."


class SelfDietWords(BaseModel):
    """The diet words the user states about themselves for this meal."""

    diet_words: list[str] = Field(default_factory=list, max_length=5, description=_DIET_WORDS)


class StatedRules(BaseModel):
    """Rules the user stated in the chat for one person. Nothing here applies before the
    diner card is confirmed."""

    allergens: list[Literal[ALLERGENS]] = Field(  # type: ignore[valid-type]
        default_factory=list,
        description="Allergies from the fixed list only; any other allergy is an avoid item.",
    )
    avoid: list[AvoidItem] = Field(
        default_factory=list,
        max_length=10,
        description=(
            "Named ingredients or ingredient groups only. Taste preferences (spicy, light) go "
            "to query and diet words go to diet_words, never here."
        ),
    )
    diet_words: list[str] = Field(
        default_factory=list,
        max_length=5,
        description=_DIET_WORDS,
    )
    # The stated allergens outside the fixed list, now in `avoid`: the tool result names them.
    # Code's own, never in the model's schema or in the dumped request.
    moved_allergens: SkipJsonSchema[list[str]] = Field(default_factory=list, exclude=True)

    @model_validator(mode="before")
    @classmethod
    def _avoid_unknown_allergens(cls, data):
        """An allergen outside the fixed list is kept as an avoided food. A value that is
        not a string stays in `allergens`, for the field's own validation."""
        if not isinstance(data, dict):
            return data
        allergens, avoid = data.get("allergens"), data.get("avoid", [])
        if not isinstance(allergens, list) or not isinstance(avoid, list):
            return data
        known, moved = [], []
        for item in allergens:
            if not isinstance(item, str) or item in ALLERGENS:
                known.append(item)
            elif item.strip():
                moved.append(item.strip())
        return {
            **data,
            "allergens": known,
            "avoid": [*avoid, *({"name": name, "kind": "restriction"} for name in moved)],
            "moved_allergens": moved,
        }


class StatedGuest(StatedRules):
    """Someone eating who is not a saved friend (saved friends appear as "Diner N")."""

    name: str | None = Field(
        default=None, description="The person as the user named them, or null when unnamed."
    )
    already_eating: bool = Field(
        default=False,
        description=(
            "True when the words are about someone the who-eats lines already include; "
            "false when the person joins now."
        ),
    )


class StatedFriendRules(StatedRules):
    """A new rule the user stated for a saved friend."""

    code: str = Field(
        description="The friend's label as it appears in the chat, such as \"Diner 2\"."
    )


class ReadAvoidGroup(BaseModel):
    """A word of `meal_avoid` that means a whole kind of food, with its dictionary category
    (plan 3b-3a spec 5.3). `category` is a plain string, not an enum: a value outside the
    dictionary's categories must not fail the whole reading (a schema failure moves it to the
    fallback model); code ignores such a value and matches the word as one food
    (`plan_card.meal_rules`)."""

    word: str = Field(description="The word, exactly as it appears in meal_avoid.")
    category: str = Field(
        description="The dictionary category the word covers: one of "
        + ", ".join(CATEGORIES)
        + "."
    )


class ParsedRequest(BaseModel):
    """What the user asked for in this conversation. A null field was not stated."""

    others_mentioned: bool = Field(
        default=False, description="True when the user says anyone else is eating."
    )
    headcount: int | None = Field(
        default=None, ge=1, description="How many people eat, the user included, if stated."
    )
    dishes: int | None = Field(
        default=None,
        ge=0,
        description=(
            "Total number of meat plus vegetable dishes, if stated. Soups, staples, desserts "
            "and snacks are not part of it. Leave null when the user gives only a meat or "
            "vegetable count without a total."
        ),
    )
    soups: int | None = Field(default=None, ge=0, description="Number of soups, if stated.")
    meat_dishes: int | None = Field(
        default=None, ge=0, description="Number of meat dishes, if the user names it."
    )
    vegetable_dishes: int | None = Field(
        default=None, ge=0, description="Number of vegetable dishes, if the user names it."
    )
    meat_bound: Bound | None = Field(
        default=None,
        description=(
            "How meat_dishes binds: exact for a plain number, at_least or at_most when the "
            "user says so. Null when meat_dishes is null."
        ),
    )
    vegetable_bound: Bound | None = Field(
        default=None,
        description=(
            "How vegetable_dishes binds: exact for a plain number, at_least or at_most when "
            "the user says so. Null when vegetable_dishes is null."
        ),
    )
    staples: int | None = Field(
        default=None,
        ge=0,
        description="Number of staple foods (rice, noodles, fried rice, buns), if stated.",
    )
    desserts: int | None = Field(default=None, ge=0, description="Number of desserts, if stated.")
    snacks: int | None = Field(default=None, ge=0, description="Number of snacks, if stated.")
    range_fields: list[CountField] = Field(
        default_factory=list,
        description=(
            "Count fields filled from the lower end of a range the user gave "
            "(\"two or three dishes\" gives dishes 2 and lists dishes here)."
        ),
    )
    mode: Literal["fridge_only", "shopping"] | None = Field(
        default=None,
        description="fridge_only to cook only from what is at home; shopping when buying is fine.",
    )
    time_limit_min: int | None = Field(
        default=None, ge=1, description="Cooking time limit in minutes, if stated."
    )
    query: str | None = Field(
        default=None, description="What the user feels like eating, in their own words."
    )
    must_use: list[str] = Field(
        default_factory=list,
        max_length=10,
        description=(
            "Ingredients the user insists on using in the meal: at least one dish must use "
            "each of them."
        ),
    )
    prefer_use: list[str] = Field(
        default_factory=list,
        max_length=10,
        description="Ingredients the user would like to use up or prefers; only a preference.",
    )
    all_use: list[str] = Field(
        default_factory=list,
        max_length=10,
        description="Ingredients that every dish of the meal must use.",
    )
    exclude_recent_days: int | None = Field(
        default=None, ge=1, description="Avoid dishes cooked in the last N days, only if asked."
    )
    # Plan 3b-1b spec 5.4. Code applies it to this meal as the meal's own rule (diner key
    # "meal"), never to a profile. An empty list states nothing.
    meal_avoid: list[str] = Field(
        default_factory=list,
        max_length=10,
        description=(
            "Ingredients or ingredient groups the user does not want at this meal only "
            "(\"今天不想吃肉\" is [\"肉\"]), as said. Never taste words (\"不要辣的\" goes to "
            "query) and never a lasting rule of a person (\"我不吃肉\" is saved with save_rule)."
        ),
    )
    # Plan 3b-3b spec 5.2: the parse states which `meal_avoid` words mean a whole kind of food.
    avoid_groups: list[ReadAvoidGroup] = Field(
        default_factory=list,
        max_length=10,
        description=(
            "The words of meal_avoid that mean a whole kind of food, each with its dictionary "
            "category. A word that means one food is not listed."
        ),
    )
    # None on requests parsed before parse_v6; a revision then compares counts with the
    # previous request instead (agent/change_rules.py).
    counts_stated_now: bool | None = Field(
        default=None,
        description=(
            "True when the newest user message itself states or changes a count of any "
            "category, as a number (\"4个菜就够了\") or relative to the plan (\"再加一道吧\"). "
            "False when the newest message states no count, even if the count fields carry "
            "counts from earlier messages. The app note about the current plan never makes "
            "it true."
        ),
    )
    guests: list[StatedGuest] = Field(
        default_factory=list,
        max_length=10,
        description=(
            "People eating who are named or described but are not saved friends (never a "
            "\"Diner N\" label), each with the allergies, avoided ingredients, and diet words "
            "the user stated. Taste preferences go to query, never to avoid."
        ),
    )
    friend_rules: list[StatedFriendRules] = Field(
        default_factory=list,
        max_length=10,
        description=(
            "New allergies, avoided ingredients, or diet words the user states for a saved "
            "friend, who appears as a \"Diner N\" label. Taste preferences go to query."
        ),
    )
    self_rules: SelfDietWords | None = Field(
        default=None,
        description=(
            "Diet words the user states for themselves; null when none. Their own allergies "
            "and avoided foods are never here: they go to offer_allergy and save_rule."
        ),
    )


def moved_allergen_names(request: ParsedRequest) -> list[str]:
    """The stated allergens outside the fixed list, once each, in the order stated."""
    people: list[StatedRules] = [*request.guests, *request.friend_rules]
    return list(dict.fromkeys(name for person in people for name in person.moved_allergens))


class PlanRequest(ParsedRequest):
    """What the user asked for in this conversation. A null field was not stated."""

    # `make_plan`'s request only: `change_diners`' `people` and the workflow parse have no
    # `favourites`. The docstring is `ParsedRequest`'s: the model reads it as the request's
    # description.

    favourites: Literal["liked", "often", "both"] | None = Field(
        default=None,
        description=(
            "Set only when the user asks for their own favourite dishes: liked for dishes "
            "they like or rate highly (\"我爱吃的\", \"我打过高分的\"); often for what they "
            "usually cook (\"老样子\", \"常做的那些\"); both for both at once "
            "(\"家里常做的、我爱吃的\"). Null for anything else, including a general wish for "
            "good food (\"想吃点好吃的\"), \"随便\", and another person's taste. Not a search "
            "query, and it names no dish: code finds the dishes."
        ),
    )


class ReadConditions(BaseModel):
    """Changes to the conditions that the message states."""

    mode: Literal["fridge_only", "shopping"] | None = Field(
        default=None,
        description="Set only when the message changes it: fridge_only or shopping.",
    )
    time_limit_min: int | None = Field(
        default=None, description="A new time limit in minutes, only when the message states one."
    )
    clear_time_limit: bool = Field(
        default=False, description="True when the message removes the time limit."
    )
    must_use: list[str] = Field(
        default_factory=list,
        description="Ingredients the message says must be used. Empty when it states none.",
    )
    prefer_use: list[str] = Field(
        default_factory=list,
        description="Ingredients the message prefers. Empty when it states none.",
    )
    no_longer_must_use: list[str] = Field(
        default_factory=list,
        description=(
            "Ingredients the conditions require that the message says no longer need to be "
            "used. Empty when it takes none back."
        ),
    )
