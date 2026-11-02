"""backfill std_unit / std_quantity for activities imported before units were standardised

Revision ID: e6a8c0d2f4b5
Revises: d4f6b8c0e2a3
Create Date: 2026-11-02 16:30:00

10/16 才加单位标准化（app/units.py）。之前导入的活动 std_unit、std_quantity 是空的，
活动表把它们显示成 “unknown unit”、算进 Needs attention，数据检查（FR-16）也误报。
这里按原单位补上；认不出的单位仍然留空（和现在导入时一样）。只改数据，不改表结构。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.units import standardize

# revision identifiers, used by Alembic.
revision: str = "e6a8c0d2f4b5"
down_revision: str | Sequence[str] | None = "d4f6b8c0e2a3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

activity = sa.table(
    "activity",
    sa.column("id", sa.Integer),
    sa.column("quantity", sa.Float),
    sa.column("unit", sa.String),
    sa.column("std_quantity", sa.Float),
    sa.column("std_unit", sa.String),
)


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(
        sa.select(activity.c.id, activity.c.quantity, activity.c.unit).where(
            activity.c.std_unit.is_(None), activity.c.unit.is_not(None)
        )
    ).all()
    for id_, quantity, unit in rows:
        std_quantity, std_unit = standardize(quantity, unit)
        if std_unit is None:
            continue
        conn.execute(
            sa.update(activity)
            .where(activity.c.id == id_)
            .values(std_quantity=std_quantity, std_unit=std_unit)
        )


def downgrade() -> None:
    # 补上的值和重新导入得到的一样，撤销时不用清掉
    pass
