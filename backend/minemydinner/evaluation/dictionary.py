"""Dictionary lookups the evaluation runners share."""

from sqlalchemy import select
from sqlalchemy.orm import Session


def dictionary_row(session: Session, model: type, name_zh: str):
    row = session.scalars(select(model).where(model.name_zh == name_zh)).one_or_none()
    if row is None:
        raise ValueError(f"{name_zh} is not in the {model.__tablename__} dictionary")
    return row
