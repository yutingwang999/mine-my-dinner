"""The conversation list's rows: a title from the first message, and the last activity."""

from sqlalchemy import func
from sqlalchemy.orm import Session

from minemydinner.models import Conversation

TITLE_LENGTH = 20
EMPTY_TITLES = {"zh": "新对话"}
DEFAULT_EMPTY_TITLE = "New conversation"


def conversation_title(text: str, locale: str) -> str:
    """The first message with whitespace runs collapsed and trimmed, cut to 20 characters
    with an ellipsis; a blank message gets the locale's default title."""
    collapsed = " ".join(text.split())
    if not collapsed:
        return EMPTY_TITLES.get(locale, DEFAULT_EMPTY_TITLE)
    if len(collapsed) > TITLE_LENGTH:
        return collapsed[:TITLE_LENGTH] + "…"
    return collapsed


def record_activity(
    session: Session, thread_id: str, first_message: str | None = None, locale: str = "en"
) -> None:
    """Note that the thread was used. With `first_message` and no row yet, creates the row;
    with a row, moves its `updated_at`; with neither, does nothing. Flushes; the caller
    commits."""
    row = session.get(Conversation, thread_id)
    if row is not None:
        row.updated_at = func.now()
    elif first_message is not None:
        session.add(Conversation(thread_id=thread_id, title=conversation_title(first_message, locale)))
    session.flush()
