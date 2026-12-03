"""The save steps shared by the save button and a typed save (plan 3c spec 6.1, plan 3b-3a
spec 5.4).

`save_newest` saves the thread's newest card: it checks the card again (`recheck`), writes
the `meal_plans` row and rebuilds the list draft. It takes no lock and checks no reply id or
card version: the button's endpoint does both before calling it, under the thread's lock; a
typed save runs inside the run, which already holds that lock (not reentrant), and the
message is about the newest card by definition.

It writes the state through neither path: the outcome carries the state update, and the
caller writes it and commits the database rows in its own order. No model call.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.agent.edits import EditError, newest_reply_id, recheck
from minemydinner.agent.plan_card import meal_constraints
from minemydinner.agent.saving import (
    card_fingerprint,
    list_view,
    same_people,
    write_saved_plan,
)
from minemydinner.models import ShoppingList
from minemydinner.planning.context import load_planning_context
from minemydinner.planning.shopping import ShoppingDraft, build_list, carry_over


@dataclass
class SaveOutcome:
    """What a save did.

    - "saved": the rows are written and flushed, not committed; `update` holds the saved
      fields (and the rewritten card when the check rewrote it), `plan_id` and `list` are set.
    - "blocked": the card has an unresolved conflict, an open one or one the check found; no
      row is written. `update` writes the marked card back when the check rewrote it.
    - "nothing": no newest card, or one with no dishes (also after the check dropped dishes
      that left the library); no row is written.
    - "already": only with `skip_saved`: the newest card, checked again, is the version already
      saved; no row is written, so a confirmed list stays confirmed.

    `card` is the newest card as it now is (None without one); `rewritten` says the check
    rewrote it."""

    status: Literal["saved", "blocked", "nothing", "already"]
    update: dict = field(default_factory=dict)
    card: dict | None = None
    rewritten: bool = False
    plan_id: int | None = None
    list: dict | None = None


def new_draft(session: Session, values: dict, card: dict, old: ShoppingDraft | None):
    ctx = load_planning_context(session, meal_constraints(values))
    constraints = values.get("constraints") or {}
    headcount = constraints.get("headcount") or len(constraints.get("diner_ids") or []) or 1
    draft = build_list(session, ctx, [r["id"] for r in card["recipes"]], headcount)
    return draft if old is None else carry_over(old, draft)


def touch(row: ShoppingList) -> None:
    """Every write of a list moves its revision and its time."""
    row.rev += 1
    row.updated_at = datetime.now(timezone.utc)


def locked_row(session: Session, plan_id: int) -> ShoppingList | None:
    return session.scalar(
        select(ShoppingList).where(ShoppingList.plan_id == plan_id).with_for_update()
    )


def _is_saved(values: dict, card: dict) -> bool:
    """Whether the thread's saved plan is this card as it now is, whichever reply saved it:
    the same dishes for the same people as the reply that saved it."""
    entry = (values.get("saved_plans") or {}).get(str(values.get("saved_plan_id")))
    if entry is None or entry["fingerprint"] != card_fingerprint(card):
        return False
    saved_card = (values.get("reply_plans") or {}).get(entry["reply_id"])
    return saved_card is not None and same_people(saved_card, card)


def save_newest(
    session: Session, thread_id: str, values: dict, locale: str, skip_saved: bool = False
) -> SaveOutcome:
    """Save the newest card of `values` (the thread's state) as the meal's plan and rebuild
    its list draft. The caller sets the label context (the card text names diners) and
    commits. With `skip_saved` (a typed save), a newest card that is already saved and
    unchanged is not saved again ("already"): saving again would rebuild the list as an
    unconfirmed draft. The button needs no such check: it is not shown on that card."""
    try:
        reply_id = newest_reply_id(values)
    except EditError:
        return SaveOutcome("nothing")
    card = values["reply_plans"][reply_id]
    if not card.get("recipes"):
        return SaveOutcome("nothing", card=card)
    if (card.get("edit") or {}).get("conflicts"):
        return SaveOutcome("blocked", card=card)
    ctx = load_planning_context(session, meal_constraints(values))
    conflicts, update = recheck(session, ctx, values, locale)
    if update:
        # A new conflict marks the card, and a dish that left the library leaves it: the
        # card is written back either way, as an edit would.
        card = update["reply_plans"][reply_id]
        values = {**values, **update}
        if conflicts:
            return SaveOutcome("blocked", update=update, card=card, rewritten=True)
        if not card["recipes"]:
            return SaveOutcome("nothing", update=update, card=card, rewritten=True)
    if skip_saved and _is_saved(values, card):
        return SaveOutcome("already", card=card)

    plan_id = write_saved_plan(session, thread_id, values, card, values.get("saved_plan_id"))
    row = locked_row(session, plan_id)
    old = None if row is None else ShoppingDraft.model_validate(row.items)
    draft = new_draft(session, values, card, old).model_dump(mode="json")
    if row is None:
        session.add(ShoppingList(plan_id=plan_id, items=draft, confirmed=False, rev=0))
    else:
        row.items = draft
        row.confirmed = False
        # A list rebuilt from another card is a new list.
        row.ever_confirmed = False
        touch(row)
    session.flush()
    saved_plans = {
        **(values.get("saved_plans") or {}),
        str(plan_id): {"reply_id": reply_id, "fingerprint": card_fingerprint(card)},
    }
    return SaveOutcome(
        "saved",
        update={**update, "saved_plan_id": plan_id, "saved_plans": saved_plans},
        card=card,
        rewritten=bool(update),
        plan_id=plan_id,
        list=list_view(session, plan_id),
    )
