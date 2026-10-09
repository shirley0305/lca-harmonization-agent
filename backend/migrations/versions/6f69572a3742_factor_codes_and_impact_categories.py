"""factor codes and impact categories

Revision ID: 6f69572a3742
Revises: 5f552abb30c6
Create Date: 2026-10-09 15:27:02.576814

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "6f69572a3742"
down_revision: str | Sequence[str] | None = "5f552abb30c6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # 下面先由 autogenerate 生成，10/9 手工补了“已有数据时”的回填步骤（见 ② 和 downgrade）
    op.create_table(
        "impact_category",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=80), nullable=False),
        sa.Column("method", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("unit", sa.String(length=30), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_impact_category")),
        sa.UniqueConstraint("code", name=op.f("uq_impact_category_code")),
    )
    op.create_table(
        "factor_impact",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("factor_id", sa.Integer(), nullable=False),
        sa.Column("impact_category_id", sa.Integer(), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(
            ["factor_id"],
            ["emission_factor.id"],
            name=op.f("fk_factor_impact_factor_id_emission_factor"),
        ),
        sa.ForeignKeyConstraint(
            ["impact_category_id"],
            ["impact_category.id"],
            name=op.f("fk_factor_impact_impact_category_id_impact_category"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_factor_impact")),
        sa.UniqueConstraint(
            "factor_id", "impact_category_id", name=op.f("uq_factor_impact_factor_id")
        ),
    )
    with op.batch_alter_table("factor_impact", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_factor_impact_factor_id"), ["factor_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_factor_impact_impact_category_id"),
            ["impact_category_id"],
            unique=False,
        )

    # 表里已有因子时，不能直接加必填列（旧行没有值 → 报错）。按三步做：
    # ① 先加可空列 → ② 回填旧数据 → ③ 再改成必填（表是空的时，②什么都不做）
    with op.batch_alter_table("emission_factor", schema=None) as batch_op:
        batch_op.add_column(sa.Column("code", sa.String(length=20), nullable=True))
    # ② 旧因子没有编号：给一个由 id 生成的临时编号；旧的 GWP 值搬到 factor_impact
    op.execute(
        "UPDATE emission_factor SET code = 'F' || CAST(id AS VARCHAR(20)) "
        "WHERE code IS NULL"
    )
    op.execute(
        "INSERT INTO impact_category (code, method, name, unit) "
        "SELECT 'gwp100', 'IPCC 2021 (PCF excl. biogenic CO2 uptake)', "
        "'climate change: GWP100', 'kg CO2-eq' "
        "WHERE EXISTS (SELECT 1 FROM emission_factor)"
    )
    op.execute(
        "INSERT INTO factor_impact (factor_id, impact_category_id, value) "
        "SELECT ef.id, ic.id, ef.gwp100_value "
        "FROM emission_factor ef, impact_category ic "
        "WHERE ic.code = 'gwp100' AND ef.gwp100_value IS NOT NULL"
    )
    # ③ 改成必填、加唯一约束，再删旧列
    with op.batch_alter_table("emission_factor", schema=None) as batch_op:
        batch_op.alter_column(
            "code", existing_type=sa.String(length=20), nullable=False
        )
        batch_op.create_unique_constraint(
            batch_op.f("uq_emission_factor_code"), ["code"]
        )
        batch_op.drop_column("gwp100_value")


def downgrade() -> None:
    """Downgrade schema."""
    # 反向同样分步：先加可空的 gwp100_value，把 factor_impact 里的 GWP 搬回来。
    # 原本就没有 GWP 的因子（如订阅才能看的 SEFR 因子）这一列只能为空，所以这里保持可空
    with op.batch_alter_table("emission_factor", schema=None) as batch_op:
        batch_op.add_column(sa.Column("gwp100_value", sa.FLOAT(), nullable=True))
    op.execute(
        "UPDATE emission_factor SET gwp100_value = ("
        "SELECT fi.value FROM factor_impact fi "
        "JOIN impact_category ic ON ic.id = fi.impact_category_id "
        "WHERE fi.factor_id = emission_factor.id AND ic.code = 'gwp100')"
    )
    with op.batch_alter_table("emission_factor", schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f("uq_emission_factor_code"), type_="unique")
        batch_op.drop_column("code")

    with op.batch_alter_table("factor_impact", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_factor_impact_impact_category_id"))
        batch_op.drop_index(batch_op.f("ix_factor_impact_factor_id"))

    op.drop_table("factor_impact")
    op.drop_table("impact_category")
