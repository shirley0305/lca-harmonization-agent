"""ask_feedback: researchers' ratings of Ask answers, which can become evaluation questions

Revision ID: c5e7a9b1d3f6
Revises: b3d5f7a9c1e4
Create Date: 2026-12-25 22:30:00

问答回答下面的 👍 / 👎 存在这里；研究员在 AI evaluation 页确认后，scripts/evaluate_ask.py 把它当一道题来跑。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c5e7a9b1d3f6"
down_revision: str | Sequence[str] | None = "b3d5f7a9c1e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "ask_feedback",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("datapoint_id", sa.Integer(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("tools", sa.JSON(), nullable=False),
        sa.Column("activity_ids", sa.JSON(), nullable=False),
        sa.Column("rating", sa.String(length=10), nullable=False),
        sa.Column("reason", sa.String(length=30), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("expected_tools", sa.JSON(), nullable=True),
        sa.Column("expected_numbers", sa.JSON(), nullable=True),
        sa.Column("created_by", sa.String(length=100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewed_by", sa.String(length=100), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["datapoint_id"],
            ["datapoint.id"],
            name=op.f("fk_ask_feedback_datapoint_id_datapoint"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ask_feedback")),
    )
    with op.batch_alter_table("ask_feedback", schema=None) as batch_op:
        for column in ("datapoint_id", "status"):
            batch_op.create_index(
                batch_op.f(f"ix_ask_feedback_{column}"), [column], unique=False
            )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("ask_feedback", schema=None) as batch_op:
        for column in ("datapoint_id", "status"):
            batch_op.drop_index(batch_op.f(f"ix_ask_feedback_{column}"))
    op.drop_table("ask_feedback")
