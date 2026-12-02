"""Saved plans as a history: list, read a plan's list, delete a plan (T1.9 spec 6.2, 6.4).

A plan outlives its conversation; it can be deleted only once the conversation is gone.
"""

from fastapi import APIRouter, Response
from sqlalchemy import delete, select

from minemydinner.agent.saving import list_view
from minemydinner.api.chat import SessionDep
from minemydinner.api.deps import ApiError
from minemydinner.models import Conversation, MealPlan, MealPlanItem, ShoppingList
from minemydinner.planning.shopping import ShoppingDraft

router = APIRouter(prefix="/api/saved-plans")


def _view(plan: MealPlan, titles: list[str], row: ShoppingList | None, existing: set[str]) -> dict:
    items = ShoppingDraft.model_validate(row.items).items if row is not None else []
    state = "none" if row is None else "confirmed" if row.confirmed else "draft"
    return {
        "plan_id": plan.id,
        "saved_at": plan.confirmed_at.isoformat(),
        "headcount": (plan.constraints or {}).get("headcount"),
        "titles": titles,
        "list_state": state,
        "items": [item.model_dump(mode="json") for item in items],
        "item_count": len(items),
        "thread_id": plan.thread_id,
        "conversation_exists": plan.thread_id in existing,
    }


@router.get("")
def list_saved_plans(session: SessionDep) -> list[dict]:
    plans = list(
        session.scalars(select(MealPlan).order_by(MealPlan.confirmed_at.desc(), MealPlan.id.desc()))
    )
    titles: dict[int, list[str]] = {}
    for plan_id, title in session.execute(
        select(MealPlanItem.plan_id, MealPlanItem.recipe_title).order_by(MealPlanItem.id)
    ):
        titles.setdefault(plan_id, []).append(title)
    lists = {row.plan_id: row for row in session.scalars(select(ShoppingList))}
    existing = set(session.scalars(select(Conversation.thread_id)))
    return [_view(p, titles.get(p.id, []), lists.get(p.id), existing) for p in plans]


@router.get("/{plan_id}/list")
def read_plan_list(plan_id: int, session: SessionDep) -> dict:
    view = list_view(session, plan_id)
    if view is None:
        raise ApiError(404, "not_found")
    return view


@router.delete("/{plan_id}", status_code=204)
def remove_saved_plan(plan_id: int, session: SessionDep) -> Response:
    plan = session.get(MealPlan, plan_id)
    if plan is None:
        raise ApiError(404, "not_found")
    if session.get(Conversation, plan.thread_id) is not None:
        raise ApiError(409, "conversation_exists")
    session.execute(delete(MealPlanItem).where(MealPlanItem.plan_id == plan_id))
    session.execute(delete(ShoppingList).where(ShoppingList.plan_id == plan_id))
    session.delete(plan)
    session.commit()
    return Response(status_code=204)
