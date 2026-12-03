"""memory_writes: one row per memory extraction, for review and evaluation

Revision ID: 0012
Revises: 0011
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0012'
down_revision: str | None = '0011'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'memory_writes',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('thread_id', sa.Text(), nullable=False),
        sa.Column('user_index', sa.Integer(), nullable=False),
        sa.Column('message', sa.Text(), nullable=False),
        sa.Column('locale', sa.Text(), nullable=False),
        sa.Column('prompt_version', sa.Text(), nullable=False),
        sa.Column('model', sa.Text(), nullable=False),
        sa.Column('extraction', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('decisions', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            'created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False
        ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_memory_writes_thread_id', 'memory_writes', ['thread_id'])


def downgrade() -> None:
    op.drop_index('ix_memory_writes_thread_id', table_name='memory_writes')
    op.drop_table('memory_writes')
