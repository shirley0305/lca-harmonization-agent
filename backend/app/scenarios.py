"""减排情景（11 的 ⑦，12/25）：如果公司做了某些改变（少用电、通勤换成地铁、货车换成电动），结果会少多少？

为什么需要：结果页告诉研究员“排放主要来自哪里”，下一个问题自然是“改哪里最有用”。情景让研究员把几条措施
排在一起，看每条省多少、合起来省多少，不用改研究里的任何数据（类比：在草稿纸上算，不动账本）。

一条措施 = 作用对象 + 改变：
- 作用对象：一个类别（Tier 1 如 “Electricity”，或完整类别如 “Electricity (Office)”），或指定的几条活动
- 改变：reduce（用量少 X%）或 switch（X% 换成另一个因子，如 电网电 → 太阳能、柴油货车 → 电动货车）

计算（全部确定性代码，和 app/lcia.py 同一套数量、单位换算、因子值、分摊份额）：
- 只动已经算进结果的 flow（研究员接受过的）；没算进去的 flow 不在结果里，情景里也不出现
- 每条 flow 记两样：用量比例 scale（reduce 乘 1 − X%）和因子组成 [(权重, 用原数量时的影响)]；
  switch 把原有权重都乘 1 − X%，再加一份 (X%, 新因子的影响)。flow 的值 = scale × Σ 权重 × 影响
  → 先少用 20% 再换 50% 因子，换掉的那部分也是少用后的量（措施按顺序叠加，每条作用于前面剩下的）
- 换因子算不出时（单位对不上又没有换算、新因子在该指标下没有值）这条 flow 在这一条措施里不变，记下原因和条数
- 每条措施的节省 = 这一条前后总量的差；合计 = 最后总量 − 现在总量
"""

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.mappings import activity_unit, conversion_for
from app.interpretation import tier1_of
from app.lcia import NO_VALUE, UNIT_MISMATCH, FlowImpact, LciaResult
from app.models import EmissionFactor, FactorImpact, ImpactCategory

MAX_MEASURES = 20


class Target(BaseModel):
    kind: Literal["category", "activities"]
    category: str | None = (
        None  # Tier 1（“Electricity”）或完整类别（“Electricity (Office)”）
    )
    activity_ids: list[int] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "Target":
        if self.kind == "category" and not (self.category or "").strip():
            raise ValueError("Choose a category.")
        if self.kind == "activities" and not self.activity_ids:
            raise ValueError("Choose at least one activity.")
        return self


class Change(BaseModel):
    kind: Literal["reduce", "switch"]
    percent: float = Field(gt=0, le=100)
    factor_id: int | None = None  # switch 时必填

    @model_validator(mode="after")
    def _check(self) -> "Change":
        if self.kind == "switch" and self.factor_id is None:
            raise ValueError("Choose the factor to switch to.")
        return self


class Measure(BaseModel):
    target: Target
    change: Change


@dataclass
class MeasureResult:
    delta: float  # 这一条措施让总量变了多少（每功能单位，负数 = 减少）
    flows: int  # 作用对象里算进了结果的 flow 数（真正变了的 = flows − skipped 合计）
    skipped: dict[str, int] = field(
        default_factory=dict
    )  # 原因 → 条数（只有 switch 会有）


@dataclass
class CategoryScenario:
    code: str
    name: str
    unit: str
    baseline: float  # 现在的总量（每功能单位）
    scenario: float  # 做完全部措施后
    measures: list[MeasureResult]

    @property
    def change(self) -> float:
        return self.scenario - self.baseline

    @property
    def share(self) -> float | None:
        return self.change / self.baseline if self.baseline else None


class ScenarioError(ValueError):
    """措施里引用了不存在的东西（活动不属于这份研究、因子不存在）。"""


def matches(flow: FlowImpact, target: Target) -> bool:
    a = flow.activity
    if target.kind == "activities":
        return a.id in target.activity_ids
    wanted = (target.category or "").strip()
    return a.category == wanted or (
        " (" not in wanted and tier1_of(a.category) == wanted
    )


def _switch_impacts(
    session: Session,
    result: LciaResult,
    flows: list[FlowImpact],
    factor: EmissionFactor,
) -> dict[int, dict[str, float | str]]:
    """每条 flow 改用 factor 时、用原数量的影响（每功能单位）；算不出时为原因。activity id → 指标代码 → 值或原因。"""
    codes = [c.category.code for c in result.categories]
    values = {
        code: value
        for code, value in session.execute(
            select(ImpactCategory.code, FactorImpact.value)
            .join(ImpactCategory, ImpactCategory.id == FactorImpact.impact_category_id)
            .where(FactorImpact.factor_id == factor.id, ImpactCategory.code.in_(codes))
        )
    }
    reference = result.datapoint.reference_amount
    out: dict[int, dict[str, float | str]] = {}
    for f in flows:
        quantity, unit = activity_unit(f.activity)
        if unit == factor.unit:
            conversion: float | None = 1.0
        else:
            c = conversion_for(session, f.activity.mapping, factor)
            conversion = c.factor if c else None
        row: dict[str, float | str] = {}
        for code in codes:
            if conversion is None or quantity is None:
                row[code] = UNIT_MISMATCH
            elif values.get(code) is None:
                row[code] = NO_VALUE
            else:
                row[code] = (
                    quantity
                    * conversion
                    * values[code]
                    * f.allocation_share
                    / reference
                )
        out[f.activity.id] = row
    return out


def _total(state: dict[int, tuple[float, list[tuple[float, float]]]]) -> float:
    return sum(s * sum(w * v for w, v in parts) for s, parts in state.values())


def evaluate(
    session: Session, result: LciaResult, measures: list[Measure]
) -> list[CategoryScenario]:
    """把措施按顺序作用在结果上，返回每个指标的现在 / 情景总量和每条措施的节省。不改数据库。"""
    if len(measures) > MAX_MEASURES:
        raise ScenarioError(f"A scenario can have at most {MAX_MEASURES} measures.")
    ids = {f.activity.id for f in result.flows}
    for m in measures:
        unknown = set(m.target.activity_ids) - ids
        if unknown:
            raise ScenarioError(f"Activities {sorted(unknown)} are not in this study.")
    factor_ids = {m.change.factor_id for m in measures if m.change.factor_id}
    factors = {
        f.id: f
        for f in session.scalars(
            select(EmissionFactor).where(EmissionFactor.id.in_(factor_ids))
        )
    }
    if missing := factor_ids - set(factors):
        raise ScenarioError(f"Factors {sorted(missing)} are not in the library.")

    out = []
    for cat in result.categories:
        code = cat.category.code
        counted = [f for f in result.flows if f.impacts.get(code) is not None]
        # activity id → (用量比例, [(权重, 用原数量时的影响)])
        state: dict[int, tuple[float, list[tuple[float, float]]]] = {
            f.activity.id: (1.0, [(1.0, f.impacts[code])])
            for f in counted  # type: ignore[list-item]
        }

        baseline = _total(state)
        results = []
        for m in measures:
            hit = [f for f in counted if matches(f, m.target)]
            before = _total(state)
            skipped: dict[str, int] = {}
            p = m.change.percent / 100
            if m.change.kind == "reduce":
                for f in hit:
                    s, parts = state[f.activity.id]
                    state[f.activity.id] = (s * (1 - p), parts)
            else:
                factor = factors[m.change.factor_id]  # type: ignore[index]
                new = _switch_impacts(session, result, hit, factor)
                for f in hit:
                    value = new[f.activity.id][code]
                    if isinstance(value, str):
                        skipped[value] = skipped.get(value, 0) + 1
                        continue
                    s, parts = state[f.activity.id]
                    state[f.activity.id] = (
                        s,
                        [(w * (1 - p), v) for w, v in parts] + [(p, value)],
                    )
            results.append(MeasureResult(_total(state) - before, len(hit), skipped))
        out.append(
            CategoryScenario(
                code=code,
                name=cat.category.name,
                unit=cat.category.unit,
                baseline=baseline,
                scenario=_total(state),
                measures=results,
            )
        )
    return out


def targets(result: LciaResult) -> list[dict[str, Any]]:
    """可以选的类别：每个 Tier 1 和每个完整类别，带算进结果的 flow 条数（下拉框用）。"""
    counts: dict[str, int] = {}
    for f in result.flows:
        if (
            not any(v is not None for v in f.impacts.values())
            or not f.activity.category
        ):
            continue
        for name in {tier1_of(f.activity.category), f.activity.category}:
            counts[name] = counts.get(name, 0) + 1
    return [{"category": k, "flows": v} for k, v in sorted(counts.items())]
