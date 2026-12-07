"""llm_call: one row per LLM request (tracing)

Revision ID: a1c3e5f7b9d2
Revises: f7b9d1e3a5c6
Create Date: 2026-12-07 11:10:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1c3e5f7b9d2"
down_revision: str | Sequence[str] | None = "f7b9d1e3a5c6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "llm_call",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("step", sa.String(length=30), nullable=False),
        sa.Column("datapoint_id", sa.Integer(), nullable=True),
        sa.Column("agent_run_id", sa.Integer(), nullable=True),
        sa.Column("model", sa.String(length=100), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "ok",
                "bad_format",
                "error",
                name="callstatus",
                native_enum=False,
                length=20,
            ),
            nullable=False,
        ),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("prompt_hash", sa.String(length=12), nullable=False),
        sa.Column("request", sa.Text(), nullable=False),
        sa.Column("response", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('ok', 'bad_format', 'error')",
            name=op.f("ck_llm_call_status_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_llm_call")),
    )
    with op.batch_alter_table("llm_call", schema=None) as batch_op:
        for column in ("step", "datapoint_id", "agent_run_id", "created_at"):
            batch_op.create_index(
                batch_op.f(f"ix_llm_call_{column}"), [column], unique=False
            )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("llm_call", schema=None) as batch_op:
        for column in ("created_at", "agent_run_id", "datapoint_id", "step"):
            batch_op.drop_index(batch_op.f(f"ix_llm_call_{column}"))
    op.drop_table("llm_call")
