"""shopping list drafts: confirmed flag, updated_at, one list per plan

Revision ID: 0008
Revises: 0007
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0008'
down_revision: str | None = '0007'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        'shopping_lists',
        sa.Column('confirmed', sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        'shopping_lists',
        sa.Column(
            'updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.drop_index(op.f('ix_shopping_lists_plan_id'), table_name='shopping_lists')
    op.create_index('ix_shopping_lists_plan_id', 'shopping_lists', ['plan_id'], unique=True)


def downgrade() -> None:
    op.drop_index('ix_shopping_lists_plan_id', table_name='shopping_lists')
    op.create_index(op.f('ix_shopping_lists_plan_id'), 'shopping_lists', ['plan_id'], unique=False)
    op.drop_column('shopping_lists', 'updated_at')
    op.drop_column('shopping_lists', 'confirmed')
