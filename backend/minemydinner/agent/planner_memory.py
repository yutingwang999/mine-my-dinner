"""The memory lines the agent engine adds to the planner's opening: today's date, the user's
taste preferences, the words of the turn and the main agent's brief. The workflow's opening
has none of them."""

from collections.abc import Sequence
from datetime import date

from langchain_core.messages import BaseMessage, HumanMessage

from minemydinner.agent.actions import action_of
from minemydinner.agent.request import REPLAN_MESSAGE
from minemydinner.settings import app_today, get_settings
from minemydinner.text_lines import one_line

PREFERENCE_TEXT_MAX = 80

_PREFERENCES_HEADER = "The user's taste preferences (soft, the user's own):"
# Only when a memory read failed (A3); the opening is otherwise unchanged.
UNAVAILABLE = "unavailable this time"
NOTES_UNAVAILABLE_LINE = f"Dish notes: {UNAVAILABLE}, so the notes lists are empty."


def planner_today() -> date:
    return app_today(get_settings())


def memory_lines(
    today: date,
    preferences: Sequence[str] | None,
    words: str | None,
    brief: str | None,
    notes_unavailable: bool = False,
) -> str:
    """The memory lines. `preferences=None` means they could not be read; `notes_unavailable`
    means the dishes' notes could not be read, so every notes list is empty."""
    lines = [f"Today: {today.isoformat()} ({today.strftime('%A')})"]
    if preferences is None:
        lines.append(f"{_PREFERENCES_HEADER} {UNAVAILABLE}")
    elif preferences:
        lines.append(_PREFERENCES_HEADER)
        # "- " counts toward the limit: a line is at most PREFERENCE_TEXT_MAX characters.
        lines.extend(f"- {one_line(p, PREFERENCE_TEXT_MAX - 2)}" for p in preferences)
    else:
        lines.append(f"{_PREFERENCES_HEADER} none")
    if notes_unavailable:
        lines.append(NOTES_UNAVAILABLE_LINE)
    quoted = f'"{words}"' if words else "none"
    lines.append(f"The user's words this turn: {quoted}")
    lines.append(f"The assistant's brief: {brief if brief else 'none'}")
    return "\n".join(lines)


def newest_user_words(messages: Sequence[BaseMessage]) -> str | None:
    """The newest user message's text, or None when it is a fixed text: a button's or "plan
    again"."""
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            text = message.text
            fixed = action_of(text) is not None or text.strip() in REPLAN_MESSAGE.values()
            return None if fixed else text
    return None
