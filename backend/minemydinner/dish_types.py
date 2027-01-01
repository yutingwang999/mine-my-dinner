"""The dish types a model can name, in the one order every model-facing schema sends them.
The main agent's search also offers "other"; that is another value set, so it has a schema of
its own.

Typing caches equal Literals whatever their order, so a second Literal of these values in
another order would share the schema of whichever was built first. Build it only here. A leaf
module: it imports nothing from `minemydinner`."""

from typing import Literal, get_args

# `DISH_TYPES` without "other"; the order here is the order of the app's schemas.
PlannerDishType = Literal[
    "meat dish", "vegetable dish", "soup", "staple food", "dessert", "snack"
]
PLANNER_DISH_TYPES: tuple[str, ...] = get_args(PlannerDishType)

# Every stored dish type, for the main agent's search filter: the planner's six, then "other".
StoredDishType = Literal[
    "meat dish", "vegetable dish", "soup", "staple food", "dessert", "snack", "other"
]
STORED_DISH_TYPES: tuple[str, ...] = get_args(StoredDishType)
