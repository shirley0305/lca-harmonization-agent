"""敏感性分析（S5，FR-31，UC-14）：把一条 flow 的因子换成 Agent 的第 2 / 第 3 个建议，结果会变多少。

为什么需要：因子匹配是专家判断最多的一步，Agent 给了 Top-3。研究员想知道——
“如果我选的不是这一个，结论会不会变？”变化很大的 flow 值得多花时间核对，变化很小的放心接受。
这是因子匹配 Agent（第 ③ 步）和结果解读（第 ④ 步）的结合点。

做法（全部是确定性代码，不调用 LLM，不改数据库）：
- 候选 = 研究员现在选的因子 + 最近一次运行的 Top-3（去重）
- 换成某个候选后的总量 = 现在的总量 − 这条 flow 现在的影响 + 换成候选后这条 flow 的影响
  （只动这一条，其余 flow 不变；和 app/lcia.py 用同一套数量、单位换算、因子值）
- 变化 = (新总量 − 现在的总量) ÷ 现在的总量
- 算不出时不当 0，写明原因：单位对不上又没有换算（unit_mismatch）、因子在该指标下没有值（no_value）、
  flow 没有数量（no_quantity）
- 列表（哪些 flow 最敏感）只看已经算进结果的 flow（研究员接受过的）：它们决定了报告的数字
"""

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.mappings import activity_unit, conversion_for, latest_suggestions
from app.lcia import NO_QUANTITY, NO_VALUE, UNIT_MISMATCH, FlowImpact, LciaResult
from app.models import EmissionFactor, FactorImpact, ImpactCategory


@dataclass
class OptionResult:
    flow_value: float | None  # 用这个因子时这条 flow 的影响（每功能单位）
    total: float | None  # 用这个因子时的总量（每功能单位）
    change: float | None  # 相对现在总量的变化（0.1 = +10%）；现在总量为 0 时为 None
    missing: str | None = None  # 算不出的原因


@dataclass
class Option:
    factor: EmissionFactor
    current: bool  # 是不是研究员现在选的那个
    rank: int | None  # Agent 给的名次；研究员自己从因子库选的为 None
    confidence: float | None
    conversion: float | None  # 1 活动单位 = ? 因子单位
    results: dict[str, OptionResult] = field(default_factory=dict)  # 指标代码 → 结果


@dataclass
class FlowSensitivity:
    flow: FlowImpact
    counted: bool  # 这条 flow 现在算进了结果（研究员接受过、能算）
    options: list[Option]

    def swing(self, code: str) -> float:
        """换成其他候选时，总量最大变化多少（绝对值）；没有能算的其他候选 → 0。"""
        changes = [
            abs(o.results[code].change)
            for o in self.options
            if not o.current and o.results[code].change is not None
        ]
        return max(changes, default=0.0)


def flow_sensitivity(
    session: Session, result: LciaResult, flow: FlowImpact
) -> FlowSensitivity | None:
    """一条 flow 的所有候选。没有 Agent 建议、也没有选因子 → None。"""
    m = flow.activity.mapping
    if m is None:
        return None
    suggestions = latest_suggestions(session, [m])[m.id]
    ids = [s.factor_id for s in suggestions]
    if m.chosen_factor_id is not None and m.chosen_factor_id not in ids:
        ids.insert(0, m.chosen_factor_id)
    if not ids:
        return None
    factors = {
        f.id: f
        for f in session.scalars(
            select(EmissionFactor).where(EmissionFactor.id.in_(ids))
        )
    }
    codes = [c.category.code for c in result.categories]
    values = {
        (fid, code): value
        for fid, code, value in session.execute(
            select(FactorImpact.factor_id, ImpactCategory.code, FactorImpact.value)
            .join(ImpactCategory, ImpactCategory.id == FactorImpact.impact_category_id)
            .where(FactorImpact.factor_id.in_(ids), ImpactCategory.code.in_(codes))
        )
    }
    by_rank = {s.factor_id: s for s in suggestions}
    quantity, unit = activity_unit(flow.activity)
    reference = result.datapoint.reference_amount
    counted = any(v is not None for v in flow.impacts.values())

    options = []
    for fid in ids:
        factor = factors[fid]
        if unit is not None and unit == factor.unit:
            conversion: float | None = 1.0
        else:
            c = conversion_for(session, m, factor)
            conversion = c.factor if c else None
        s = by_rank.get(fid)
        option = Option(
            factor=factor,
            current=fid == m.chosen_factor_id,
            rank=s.rank if s else None,
            confidence=s.confidence if s else None,
            conversion=conversion,
        )
        for cat in result.categories:
            code = cat.category.code
            base_total = cat.per_fu
            base_flow = flow.impacts.get(code) or 0.0  # 没算进结果的 flow 现在贡献 0
            value = values.get((fid, code))
            missing = (
                NO_QUANTITY
                if quantity is None
                else UNIT_MISMATCH
                if conversion is None
                else NO_VALUE
                if value is None
                else None
            )
            if missing:
                option.results[code] = OptionResult(None, None, None, missing)
                continue
            flow_value = (
                quantity * conversion * value * flow.allocation_share / reference  # type: ignore[operator]
            )
            total = base_total - base_flow + flow_value
            change = (total - base_total) / base_total if base_total else None
            option.results[code] = OptionResult(flow_value, total, change)
        options.append(option)
    # 现在选的排第一，其余按 Agent 名次
    options.sort(key=lambda o: (not o.current, o.rank or 99))
    return FlowSensitivity(flow=flow, counted=counted, options=options)


def most_sensitive(
    session: Session, result: LciaResult, code: str, top: int = 10
) -> list[FlowSensitivity]:
    """算进结果的 flow 里，换因子后总量变化最大的 N 条（只列至少有一个其他候选能算的；变化为 0 的也列，说明结果稳）。"""
    out = []
    for flow in result.flows:
        if flow.impacts.get(code) is None:
            continue
        fs = flow_sensitivity(session, result, flow)
        if fs is not None and any(
            not o.current and o.results[code].change is not None for o in fs.options
        ):
            out.append(fs)
    out.sort(key=lambda fs: fs.swing(code), reverse=True)
    return out[:top]
