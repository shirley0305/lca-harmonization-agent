"""stage allocation (share of organisation-level totals)

Revision ID: a7c3d2e1f9b0
Revises: 49cf058aaf06
Create Date: 2026-10-26 11:30:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7c3d2e1f9b0"
down_revision: str | Sequence[str] | None = "49cf058aaf06"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("life_cycle_stage", schema=None) as batch_op:
        batch_op.add_column(sa.Column("allocation_amount", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("allocation_total", sa.Float(), nullable=True))
        batch_op.add_column(
            sa.Column("allocation_basis", sa.String(length=50), nullable=True)
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("life_cycle_stage", schema=None) as batch_op:
        batch_op.drop_column("allocation_basis")
        batch_op.drop_column("allocation_total")
        batch_op.drop_column("allocation_amount")
