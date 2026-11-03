"""activity.ghg_scope: the GHG scope a researcher set (FR-35)

Revision ID: f7b9d1e3a5c6
Revises: e6a8c0d2f4b5
Create Date: 2026-11-03 21:00:00

GHG scope（Scope 1 / 2 / 3 的各类别）按规则现算（app/ghg_scope.py），只存研究员改过的，
如 "1"、"2"、"3.7"；没改为空。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f7b9d1e3a5c6"
down_revision: str | Sequence[str] | None = "e6a8c0d2f4b5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("activity") as batch:
        batch.add_column(sa.Column("ghg_scope", sa.String(length=8), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("activity") as batch:
        batch.drop_column("ghg_scope")
