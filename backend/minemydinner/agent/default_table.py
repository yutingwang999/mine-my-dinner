"""The default composition table: how many dishes and soups a meal gets by headcount when the
user states no counts. A user preference with a built-in fallback."""

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from minemydinner.models import AppPreference

DEFAULT_COUNTS_KEY = "default_counts"

DefaultTable = tuple[tuple[int, int], ...]

# Rows for 1, 2, 3, 4, 5 and "6 or more" people; each row is (dishes, soups).
BUILTIN_TABLE: DefaultTable = ((1, 0), (2, 0), (2, 1), (2, 1), (3, 1), (3, 1))


TABLE_ROWS = len(BUILTIN_TABLE)


def load_default_table(session: Session) -> DefaultTable:
    row = session.get(AppPreference, DEFAULT_COUNTS_KEY)
    if row is None or not row.value:
        return BUILTIN_TABLE
    return tuple((int(dishes), int(soups)) for dishes, soups in row.value)


def save_default_table(session: Session, rows: DefaultTable) -> None:
    value = [[dishes, soups] for dishes, soups in rows]
    statement = insert(AppPreference).values(key=DEFAULT_COUNTS_KEY, value=value)
    statement = statement.on_conflict_do_update(
        index_elements=["key"], set_={"value": statement.excluded.value}
    )
    session.execute(statement)
    session.commit()
