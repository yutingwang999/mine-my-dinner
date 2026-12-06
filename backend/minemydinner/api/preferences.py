"""App preferences."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from minemydinner.agent.default_table import (
    BUILTIN_TABLE,
    TABLE_ROWS,
    load_default_table,
    save_default_table,
)
from minemydinner.agent.request import get_request_style, set_request_style
from minemydinner.db import get_session
from minemydinner.planning.validate import MAX_TOTAL_COUNT

router = APIRouter(prefix="/api/preferences")

SessionDep = Annotated[Session, Depends(get_session)]


class RequestStyle(BaseModel):
    value: Literal["ask_first", "plan_then_adjust"] | None


@router.get("/request-style")
def read_request_style(session: SessionDep) -> RequestStyle:
    return RequestStyle(value=get_request_style(session))


@router.put("/request-style")
def write_request_style(body: RequestStyle, session: SessionDep) -> RequestStyle:
    set_request_style(session, body.value)
    return RequestStyle(value=get_request_style(session))


class CountsRow(BaseModel):
    dishes: int = Field(ge=1, le=MAX_TOTAL_COUNT)
    soups: int = Field(ge=0, le=MAX_TOTAL_COUNT - 1)

    @field_validator("soups")
    @classmethod
    def _fits(cls, soups: int, info) -> int:
        dishes = info.data.get("dishes")
        if dishes is not None and dishes + soups > MAX_TOTAL_COUNT:
            raise ValueError(f"dishes and soups together are at most {MAX_TOTAL_COUNT}")
        return soups


class DefaultCountsBody(BaseModel):
    rows: list[CountsRow] = Field(min_length=TABLE_ROWS, max_length=TABLE_ROWS)


class DefaultCounts(DefaultCountsBody):
    builtin: list[CountsRow]


def _default_counts(session: Session) -> DefaultCounts:
    def rows(table):
        return [CountsRow(dishes=dishes, soups=soups) for dishes, soups in table]

    return DefaultCounts(rows=rows(load_default_table(session)), builtin=rows(BUILTIN_TABLE))


@router.get("/default-counts")
def read_default_counts(session: SessionDep) -> DefaultCounts:
    return _default_counts(session)


@router.put("/default-counts")
def write_default_counts(body: DefaultCountsBody, session: SessionDep) -> DefaultCounts:
    save_default_table(session, tuple((row.dishes, row.soups) for row in body.rows))
    return _default_counts(session)
