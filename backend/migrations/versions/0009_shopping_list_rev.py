"""shopping list revision: a write names the revision it was built on

Revision ID: 0009
Revises: 0008
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0009'
down_revision: str | None = '0008'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        'shopping_lists',
        sa.Column('rev', sa.Integer(), server_default='0', nullable=False),
    )


def downgrade() -> None:
    op.drop_column('shopping_lists', 'rev')
