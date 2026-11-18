"""研究员手动录入的排放因子（FR-10 的第 5 个审核操作：“enter a factor manually”）。

什么时候用：Agent 的 Top-3 都不对、因子库里也搜不到合适的（例如公司自己的供应商给了一个产品碳足迹）。
研究员填名字、单位、每单位的影响值（至少 GWP100）、地区和来源，系统把它存进因子库，再给这条活动选上。

为什么存进因子库，而不是只挂在这一条活动上：
- 后面的计算、导出、敏感性、问答都只认“选了哪个因子”，存成普通因子就一行都不用改
- 同一个因子可以在别的活动上再搜到、再用（编号 M0001、M0002…，来源 “Researcher-entered”）
- 下次匹配时它也进候选（retrieve.py 的索引按因子数量自动重建）

来源（reference）必填：手填的数字最需要说清楚从哪来（NFR-06 可追溯），存在 derivation_note，导出时带出。
这个来源可以对外展示（public_ok）：是研究员自己录的值，不是 ecoinvent 的许可数据。
"""

import math
import re

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import EmissionFactor, FactorImpact, FactorSource, ImpactCategory

SOURCE_NAME = "Researcher-entered"
SOURCE_VERSION = "manual"
CODE_PREFIX = "M"


class ManualFactorIn(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    unit: str = Field(
        min_length=1, max_length=50
    )  # 每“1 个这个单位”的影响，如 kg、kWh、unit
    # 指标编号 → 每单位的值，如 {"gwp100": 2.3}；至少一个。只填 GWP 时其他指标显示覆盖率不足（和 SEFR 因子一样）
    values: dict[str, float] = Field(min_length=1, max_length=30)
    geography: str | None = Field(default=None, max_length=50)
    reference: str = Field(
        min_length=1, max_length=1000
    )  # 值从哪来（报告、供应商、计算方法）

    @field_validator("name", "unit", "reference")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("must not be blank")
        return v

    @field_validator("geography")
    @classmethod
    def _geo(cls, v: str | None) -> str | None:
        v = " ".join(v.split()) if v else ""
        return v or None

    @field_validator("values")
    @classmethod
    def _finite(cls, v: dict[str, float]) -> dict[str, float]:
        # 可以是负数（回收抵扣等），但不能是 NaN / 无穷大
        if any(not math.isfinite(x) for x in v.values()):
            raise ValueError("values must be finite numbers")
        return v


class UnknownCategory(ValueError):
    def __init__(self, codes: list[str]):
        super().__init__(", ".join(codes))
        self.codes = codes


def manual_source(session: Session) -> FactorSource:
    source = session.scalars(
        select(FactorSource).where(FactorSource.name == SOURCE_NAME)
    ).first()
    if source is None:
        source = FactorSource(
            name=SOURCE_NAME,
            version=SOURCE_VERSION,
            licence_note="Entered by researchers during review, with the reference they recorded.",
            public_ok=True,
        )
        session.add(source)
        session.flush()
    return source


def next_code(session: Session) -> str:
    codes = session.scalars(
        select(EmissionFactor.code).where(EmissionFactor.code.like(f"{CODE_PREFIX}%"))
    )
    numbers = [int(m.group(1)) for c in codes if (m := re.fullmatch(r"M(\d+)", c))]
    return f"{CODE_PREFIX}{max(numbers, default=0) + 1:04d}"


def create_manual_factor(session: Session, data: ManualFactorIn) -> EmissionFactor:
    """建一个手动因子（不 commit）。指标编号不认识 → UnknownCategory。"""
    categories = {
        c.code: c
        for c in session.scalars(
            select(ImpactCategory).where(ImpactCategory.code.in_(list(data.values)))
        )
    }
    unknown = sorted(set(data.values) - set(categories))
    if unknown:
        raise UnknownCategory(unknown)
    factor = EmissionFactor(
        code=next_code(session),
        source=manual_source(session),
        name=data.name,
        unit=data.unit,
        geography=data.geography,
        derivation_note=data.reference,
    )
    session.add(factor)
    session.flush()
    for code, value in data.values.items():
        session.add(
            FactorImpact(
                factor_id=factor.id, impact_category_id=categories[code].id, value=value
            )
        )
    session.flush()
    return factor
