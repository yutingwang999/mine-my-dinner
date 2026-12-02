"""The conversation list: list, rename and delete (T1.9 spec 6).

Delete holds the thread's lock, so a conversation whose run is streaming is refused
(`thread_busy`) and nothing is deleted.
"""

from fastapi import APIRouter, Response
from pydantic import BaseModel
from sqlalchemy import select

from minemydinner.agent.conversations import delete_conversation
from minemydinner.api.chat import RuntimeDep, SessionDep
from minemydinner.api.deps import ApiError
from minemydinner.api.thread_locks import LOCK_WAIT_SECONDS, thread_lock
from minemydinner.models import Conversation

router = APIRouter(prefix="/api/conversations")

MAX_TITLE = 60


class RenameBody(BaseModel):
    title: str


def _view(row: Conversation) -> dict:
    return {"thread_id": row.thread_id, "title": row.title, "updated_at": row.updated_at.isoformat()}


@router.get("")
def list_conversations(session: SessionDep) -> list[dict]:
    rows = session.scalars(select(Conversation).order_by(Conversation.updated_at.desc()))
    return [_view(row) for row in rows]


@router.patch("/{thread_id}")
def rename_conversation(thread_id: str, body: RenameBody, session: SessionDep) -> dict:
    title = body.title.strip()
    if not 1 <= len(title) <= MAX_TITLE:
        raise ApiError(422, "invalid_title")
    row = session.get(Conversation, thread_id)
    if row is None:
        raise ApiError(404, "not_found")
    # A rename is not activity: `updated_at` is left alone.
    row.title = title
    session.commit()
    return _view(row)


@router.delete("/{thread_id}", status_code=204)
def remove_conversation(thread_id: str, session: SessionDep, runtime: RuntimeDep) -> Response:
    if session.get(Conversation, thread_id) is None:
        raise ApiError(404, "not_found")
    with thread_lock(thread_id, LOCK_WAIT_SECONDS):
        delete_conversation(session, runtime.graph.checkpointer, thread_id)
    return Response(status_code=204)
