"""correction memory (S2, FR-18): unit, display name, last change

Revision ID: d4f6b8c0e2a3
Revises: c3e5a7b9d1f2
Create Date: 2026-11-02 10:30:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4f6b8c0e2a3"
down_revision: str | Sequence[str] | None = "c3e5a7b9d1f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # 表在第一次迁移就建好了，但一直没写入过（S2 之前没有代码用它）
    with op.batch_alter_table("correction_memory", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "activity_name",
                sa.String(length=500),
                server_default="",
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column("unit", sa.String(length=50), server_default="", nullable=False)
        )
        batch_op.add_column(
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column(
                "updated_by", sa.String(length=100), server_default="", nullable=False
            )
        )
        batch_op.create_unique_constraint(
            batch_op.f("uq_correction_memory_activity_name_norm"),
            ["activity_name_norm", "unit"],
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("correction_memory", schema=None) as batch_op:
        batch_op.drop_constraint(
            batch_op.f("uq_correction_memory_activity_name_norm"), type_="unique"
        )
        batch_op.drop_column("updated_by")
        batch_op.drop_column("updated_at")
        batch_op.drop_column("unit")
        batch_op.drop_column("activity_name")
