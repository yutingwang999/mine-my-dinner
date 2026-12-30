"""The main agent's own tool argument schemas (A1): copies of the workflow parser's
`ParsedRequest` with its nested models (agent/request.py) and of the follow-up reader's
`ReadConditions` (agent/follow_up.py). The main agent owns them so a later change to one side
never moves the other's schema or version. Today they send the same JSON schema byte for byte
(tests/test_main_schemas.py), except that `make_plan`'s `PlanRequest` adds `favourites`.
Validator bodies are not copied: both sides call the same
module-level function of the home module."""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from minemydinner.agent.request import known_allergen_names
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
        description="Diet words as said (\"吃素\", \"vegetarian\", \"vegan\"), never in avoid.",
    )

    @field_validator("allergens", mode="before")
    @classmethod
    def _known_allergens(cls, value):
        return known_allergen_names(value)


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
            "query) and never a lasting rule of a person (\"我不吃肉\" goes to self_rules)."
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
    self_rules: StatedRules | None = Field(
        default=None,
        description=(
            "Allergies, avoided ingredients, or diet words the user states for themselves; "
            "null when none. Taste preferences go to query, never to avoid."
        ),
    )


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
    any_mix: bool = Field(
        default=False,
        description=(
            "True only when the message says meat and vegetable dishes may come in any mix."
        ),
    )
    no_longer_must_use: list[str] = Field(
        default_factory=list,
        description=(
            "Ingredients the conditions require that the message says no longer need to be "
            "used. Empty when it takes none back."
        ),
    )
