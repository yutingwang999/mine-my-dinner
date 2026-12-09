"""Saving the newest plan card and editing its shopping list (plan 3c spec 6.1-6.6).

No model call and no chat message. Save holds the thread's lock (it reads the state and
writes it back, like an edit); the list endpoints touch only the list's row, under a row
lock, so a list edit never waits for a run.

Two tabs: a save names the card version it showed (`card_version`), and a list write the
list revision it was made on (`rev`). Either is refused (`stale_card`, `stale_list`) when
the card or the list changed since, and nothing is written.
"""

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field, StringConstraints, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.agent.conversations import record_activity
from minemydinner.agent.plan_card import client_card
from minemydinner.agent.saving import list_view
from minemydinner.agent.saving_flow import locked_row, save_newest, touch
from minemydinner.api.chat import RuntimeDep, _snapshot, card_writer
from minemydinner.api.deps import ApiError
from minemydinner.api.plan_edits import (
    CardVersion,
    ReplyId,
    SessionDep,
    _editable,
    _offered,
    _thread_labels,
)
from minemydinner.api.thread_locks import thread_lock
from minemydinner.models import ShoppingList
from minemydinner.planning.shopping import GROUP_ORDER, ListItem, ShoppingDraft, group_of

router = APIRouter(prefix="/api/chat")

# The most lines a list may hold.
MAX_ITEMS = 200

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Key = Annotated[str, Field(min_length=1, max_length=200)]


class SaveBody(BaseModel):
    reply_id: ReplyId
    card_version: CardVersion
    locale: Literal["zh", "en"]


class ClientItem(BaseModel):
    """A list line as the client sends it. Only the user's fields are read: a generated
    line's facts (`parts`, `shortfall`, `group`) stay as stored, and anything else the client
    sends is ignored."""

    key: Key | None = None
    group: str
    names: list[Name] = Field(min_length=1, max_length=20)
    note: str | None = Field(default=None, max_length=200)
    edited: bool = False

    @field_validator("group")
    @classmethod
    def _known_group(cls, value: str) -> str:
        if value not in GROUP_ORDER:
            raise ValueError("unknown group")
        return value


class ListBody(BaseModel):
    items: list[ClientItem] = Field(max_length=MAX_ITEMS)
    removed_keys: list[Key] = Field(default_factory=list, max_length=MAX_ITEMS)
    # The list revision the client built this body on (`ListView.rev`).
    rev: int


class GroupBody(BaseModel):
    name: Name


@router.post("/threads/{thread_id}/plan/save")
def save_plan(
    thread_id: str, body: SaveBody, runtime: RuntimeDep, session: SessionDep
) -> dict[str, Any]:
    """Save the newest card as the meal's plan and rebuild its list draft. Refused while the
    card has an unresolved conflict, also one found by checking it again now. The save steps
    are shared with a typed save (`save_newest`); the lock and the reply-id and version checks
    are the button's own."""
    with thread_lock(thread_id):
        config, state, _ = _editable(runtime, thread_id, body.reply_id, body.card_version)
        values = state.values
        # The state is written as the output of the node that shows the card (present_plan,
        # or the end of an agent turn), so the thread's next step stays the end.
        graph, as_node = card_writer(runtime, thread_id)
        with _offered(runtime, thread_id), _thread_labels(session, values, body.locale):
            outcome = save_newest(session, thread_id, values, body.locale)
        if outcome.status != "saved":
            if outcome.update:
                # The check rewrote the card (a new conflict, a dish that left the library):
                # it is written back either way, as an edit would.
                graph.update_state(config, outcome.update, as_node=as_node)
            if outcome.status == "blocked":
                raise ApiError(
                    409, "unresolved_conflicts", extra={"plan": client_card(outcome.card)}
                )
            raise ApiError(409, "no_plan")
        plan_id = outcome.plan_id
        # The card as saved, when the check rewrote it (a dish left the library); else None.
        rewritten = client_card(outcome.card) if outcome.rewritten else None
        old_id = values.get("saved_plan_id")
        old_plans = dict(values.get("saved_plans") or {})

        # The database writes are flushed, not committed, while the state is written: a
        # failed state write rolls them back. A failed commit after it puts the state's saved
        # fields back, so the two never disagree.
        try:
            graph.update_state(config, outcome.update, as_node=as_node)
        except Exception:
            session.rollback()
            raise
        try:
            record_activity(session, thread_id)
            session.commit()
        except Exception:
            session.rollback()
            graph.update_state(
                config, {"saved_plan_id": old_id, "saved_plans": old_plans}, as_node=as_node
            )
            raise
    return {"plan_id": plan_id, "list": list_view(session, plan_id), "plan": rewritten}


def _saved_plan(runtime, thread_id: str, plan_id: int) -> None:
    """Refuse a plan this thread never saved. Reads the state; never writes it."""
    _, state = _snapshot(runtime, thread_id)
    if str(plan_id) not in (state.values.get("saved_plans") or {}):
        raise ApiError(404, "not_found")


def _merged(stored: ShoppingDraft, body: ListBody) -> ShoppingDraft:
    """The client's list on the stored one: generated lines keep their facts and take the
    user's names, note and edited mark; any other line is a line added by hand. A generated
    line is removed only when `removed_keys` names it: one the client did not send stays as
    stored. A line added by hand that the client did not send is gone: safe, as the body
    was built on the stored revision (`_write_list` refuses any other)."""
    generated = {item.key: item for item in stored.items if not item.added}
    removing = {key for key in body.removed_keys if key in generated}
    sent: dict[str, ListItem] = {}
    added: list[ListItem] = []
    for item in body.items:
        if item.key in removing:
            continue
        base = generated.get(item.key) if item.key is not None else None
        if base is not None:
            if item.key in sent:
                raise ApiError(422, "duplicate_key")
            if item.note is None and base.note is not None:
                # An emptied amount returns the line to its generated amount: not an edit
                # (T1.9b spec 6.6 item 4); a name changed in the same write still is.
                edited = item.names != base.names
            else:
                edited = item.edited or item.names != base.names or item.note != base.note
            sent[item.key] = base.model_copy(
                update={"names": item.names, "note": item.note, "edited": edited}
            )
            continue
        key = item.key if item.key and item.key.startswith("u:") else None
        if key is None or key in sent or any(a.key == key for a in added):
            key = f"u:{uuid.uuid4().hex}"
        added.append(
            ListItem(
                key=key,
                group=item.group,
                names=item.names,
                note=item.note,
                added=True,
                edited=item.edited,
            )
        )
    # Earlier removals stay: a removed line's facts are gone, so it comes back only when the
    # plan is saved again.
    removed = list(dict.fromkeys([*stored.removed_keys, *(k for k in generated if k in removing)]))
    kept = [sent.get(key, base) for key, base in generated.items() if key not in removing]
    items = sorted([*kept, *added], key=lambda i: GROUP_ORDER.index(i.group))
    return ShoppingDraft(items=items, removed_keys=removed, servings_notes=stored.servings_notes)


def _write_list(
    runtime, session: Session, thread_id: str, plan_id: int, body: ListBody, confirmed: bool
) -> dict[str, Any]:
    _saved_plan(runtime, thread_id, plan_id)
    row = locked_row(session, plan_id)
    if row is None:
        raise ApiError(404, "not_found")
    if row.rev != body.rev:
        # Built on a list that changed since (another tab, or a re-save): nothing is written.
        raise ApiError(409, "stale_list")
    draft = _merged(ShoppingDraft.model_validate(row.items), body)
    row.items = draft.model_dump(mode="json")
    row.confirmed = confirmed
    if confirmed:
        row.ever_confirmed = True
    touch(row)
    record_activity(session, thread_id)
    session.commit()
    return list_view(session, plan_id)


@router.get("/threads/{thread_id}/shopping-lists/{plan_id}")
def read_list(
    thread_id: str, plan_id: int, runtime: RuntimeDep, session: SessionDep
) -> dict[str, Any]:
    _saved_plan(runtime, thread_id, plan_id)
    view = list_view(session, plan_id)
    if view is None:
        raise ApiError(404, "not_found")
    return view


@router.put("/threads/{thread_id}/shopping-lists/{plan_id}")
def save_list(
    thread_id: str, plan_id: int, body: ListBody, runtime: RuntimeDep, session: SessionDep
) -> dict[str, Any]:
    """Save the draft as edited; a confirmed list becomes unconfirmed (spec 6.4)."""
    return _write_list(runtime, session, thread_id, plan_id, body, confirmed=False)


@router.post("/threads/{thread_id}/shopping-lists/{plan_id}/confirm")
def confirm_list(
    thread_id: str, plan_id: int, body: ListBody, runtime: RuntimeDep, session: SessionDep
) -> dict[str, Any]:
    """Save the lines as the shopping list: what the client then copies is what is saved."""
    return _write_list(runtime, session, thread_id, plan_id, body, confirmed=True)


@router.post("/threads/{thread_id}/shopping-lists/group")
def line_group(thread_id: str, body: GroupBody, session: SessionDep) -> dict[str, str]:
    """The group of a line added by hand: the dictionary entry's category its name matches
    (personal aliases included), else "other"."""
    return {"group": group_of(session, body.name)}
