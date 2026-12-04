"""The conversation list's rows: a title from the first message, and the last activity."""

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from minemydinner.models import Conversation, MealPlan, MemoryWrite, ShoppingList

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


def delete_conversation(session: Session, checkpointer, thread_id: str) -> None:
    """Delete a conversation: its unconfirmed shopping lists and its memory write records,
    then its checkpoints, then its row. Saved plans, confirmed lists, the run records and the
    memories themselves stay. The checkpoints go before the row, so a failure leaves the row
    to retry; the session commits last."""
    plan_ids = select(MealPlan.id).where(MealPlan.thread_id == thread_id)
    session.execute(
        delete(ShoppingList).where(
            ShoppingList.plan_id.in_(plan_ids), ShoppingList.confirmed.is_(False)
        )
    )
    session.execute(delete(MemoryWrite).where(MemoryWrite.thread_id == thread_id))
    checkpointer.delete_thread(thread_id)
    session.execute(delete(Conversation).where(Conversation.thread_id == thread_id))
    session.commit()
