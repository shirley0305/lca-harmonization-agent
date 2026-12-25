"""ask_conversation, ask_turn: Ask conversations kept on the server, with a summary of earlier turns

Revision ID: d7f9b1c3e5a7
Revises: c5e7a9b1d3f6
Create Date: 2026-12-25 23:00:00

问答对话原来只在浏览器里（刷新就没了）；现在每个人的对话存在服务器，长对话更早的部分压缩成摘要。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d7f9b1c3e5a7"
down_revision: str | Sequence[str] | None = "c5e7a9b1d3f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "ask_conversation",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("datapoint_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.String(length=100), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("summary_turns", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["datapoint_id"],
            ["datapoint.id"],
            name=op.f("fk_ask_conversation_datapoint_id_datapoint"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ask_conversation")),
    )
    with op.batch_alter_table("ask_conversation", schema=None) as batch_op:
        for column in ("datapoint_id", "user_id", "updated_at"):
            batch_op.create_index(
                batch_op.f(f"ix_ask_conversation_{column}"), [column], unique=False
            )
    op.create_table(
        "ask_turn",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("conversation_id", sa.Integer(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["ask_conversation.id"],
            name=op.f("fk_ask_turn_conversation_id_ask_conversation"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ask_turn")),
    )
    with op.batch_alter_table("ask_turn", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_ask_turn_conversation_id"), ["conversation_id"], unique=False
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("ask_turn", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_ask_turn_conversation_id"))
    op.drop_table("ask_turn")
    with op.batch_alter_table("ask_conversation", schema=None) as batch_op:
        for column in ("datapoint_id", "user_id", "updated_at"):
            batch_op.drop_index(batch_op.f(f"ix_ask_conversation_{column}"))
    op.drop_table("ask_conversation")
