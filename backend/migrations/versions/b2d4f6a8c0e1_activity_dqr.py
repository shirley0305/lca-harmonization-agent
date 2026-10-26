"""activity data quality ratings (replace the unused data_quality text column)

Revision ID: b2d4f6a8c0e1
Revises: a7c3d2e1f9b0
Create Date: 2026-10-26 16:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b2d4f6a8c0e1"
down_revision: str | Sequence[str] | None = "a7c3d2e1f9b0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("activity", schema=None) as batch_op:
        batch_op.add_column(sa.Column("dqr", sa.JSON(), nullable=True))
        batch_op.drop_column("data_quality")  # 从没写入过（10/26 核对）


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("activity", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("data_quality", sa.String(length=50), nullable=True)
        )
        batch_op.drop_column("dqr")
