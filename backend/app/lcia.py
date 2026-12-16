"""LCIA 计算（M4，#11）：影响 = 数量 × 单位换算 × 因子值，再除以参考流数量 → 每功能单位的结果。

为什么单独一个文件：计算是整个系统最需要“算对”的地方，写成和接口无关的函数，测试可以直接验证数字。
全部是确定性代码，不用 LLM（设计原则：LLM 负责理解和判断，计算交给代码）。

规则（10/19 定）：
- 只算研究员**已接受**（approved）的映射；待审的、确认“没有合适因子”的都不算进总量
- 缺值绝不悄悄当 0：每条算不出的 flow 都记下原因，每个指标给出覆盖率（有值的 flow 占比）
- 所有 flow 都按正数相加：导入时数量已取绝对值（Matrix 里输入为负、输出为正只是方向记号）；
  中间流（把阶段串成链的 +1 / −1）存在 process_link，不是活动，不会重复计算
- 结果 ÷ Goal & Scope 的参考流数量 = 每功能单位（专家 Matrix 里是 ÷ Conversion 列的系数）
- 分摊（10/26）：阶段设了分摊份额（如 合同人日 ÷ 全公司年人日）时，这个阶段的 flow 乘上份额——
  全组织一年的总量只有这一份算给这份研究。没设 = 份额 1
"""

from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.mappings import activity_unit, conversion_for
from app.models import (
    Activity,
    Datapoint,
    EfMapping,
    EmissionFactor,
    FactorImpact,
    ImpactCategory,
    MappingStatus,
    Process,
    SourceFile,
)

# 一条 flow 算不出结果的原因（前端据此显示说明）
NOT_MATCHED = "not_matched"  # 还没有匹配因子
NOT_REVIEWED = "not_reviewed"  # 有建议，但研究员还没接受
NO_SUITABLE_FACTOR = "no_suitable_factor"  # 研究员确认没有合适因子
NO_QUANTITY = "no_quantity"  # 文件里没有数量
UNIT_MISMATCH = "unit_mismatch"  # 单位和因子不同，又没有换算
NO_VALUE = "no_value"  # 这个因子在该指标下没有值（如 SEFR 因子只有 GWP）


@dataclass
class FlowImpact:
    activity: Activity
    factor: EmissionFactor | None
    quantity: float | None  # 换算成因子单位之前（标准化后的）
    unit: str | None
    conversion_factor: float | None  # 1 活动单位 = ? 因子单位；单位相同时为 1
    converted_quantity: float | None  # 换算成因子单位后的数量
    # 指标代码 → 这条 flow 的影响（每功能单位）；算不出时为 None，原因在 missing
    impacts: dict[str, float | None] = field(default_factory=dict)
    missing: dict[str, str] = field(default_factory=dict)  # 指标代码 → 原因
    # 指标代码 → 选中因子在这个指标下的值（每 1 因子单位）；没有因子或没有值时为 None（导出用）
    factor_values: dict[str, float | None] = field(default_factory=dict)
    # 所在阶段的分摊份额（全组织总量里算给这份研究的比例）；不分摊 = 1
    allocation_share: float = 1.0


@dataclass
class Coverage:
    flows: int  # 这个 datapoint 一共几条 flow
    with_value: int  # 算出了值的几条
    missing: dict[str, int]  # 原因 → 条数

    @property
    def share(self) -> float:
        return self.with_value / self.flows if self.flows else 0.0


@dataclass
class CategoryTotal:
    category: ImpactCategory
    total: float  # 整个参考流（如一份合同）的总量
    per_fu: float  # 每功能单位
    coverage: Coverage


@dataclass
class LciaResult:
    datapoint: Datapoint
    categories: list[CategoryTotal]
    flows: list[FlowImpact]
    process_names: dict[int, str]
    warnings: list[str]


class GoalScopeIncomplete(Exception):
    """没有参考流数量或没选指标：算不出每功能单位的结果。"""


def _blocker(
    mapping: EfMapping | None, quantity: float | None, has_unit: bool
) -> str | None:
    """整条 flow（所有指标）都算不出的原因；能算返回 None。顺序 = 研究员该先处理什么。"""
    if mapping is None:
        return NOT_MATCHED
    if mapping.status == MappingStatus.REJECTED or (
        mapping.status == MappingStatus.APPROVED and mapping.chosen_factor_id is None
    ):
        return NO_SUITABLE_FACTOR
    if mapping.status != MappingStatus.APPROVED:
        return NOT_REVIEWED
    if quantity is None:
        return NO_QUANTITY
    if not has_unit:
        return UNIT_MISMATCH
    return None


def calculate(session: Session, dp: Datapoint) -> LciaResult:
    categories = list(dp.impact_categories)
    if not dp.reference_amount or not categories:
        raise GoalScopeIncomplete
    codes = [c.code for c in categories]
    shares = {s.id: s.allocation_share for s in dp.stages}

    activities = list(
        session.scalars(
            select(Activity)
            .where(Activity.datapoint_id == dp.id)
            .order_by(Activity.source_file_id, Activity.source_row, Activity.id)
        )
    )
    mappings = {
        m.activity_id: m
        for m in session.scalars(
            select(EfMapping).where(
                EfMapping.activity_id.in_([a.id for a in activities])
            )
        )
    }
    factor_ids = {m.chosen_factor_id for m in mappings.values() if m.chosen_factor_id}
    factors = {
        f.id: f
        for f in session.scalars(
            select(EmissionFactor).where(EmissionFactor.id.in_(factor_ids))
        )
    }
    # (因子 id, 指标代码) → 值；只取需要的因子和指标
    values = {
        (fid, code): value
        for fid, code, value in session.execute(
            select(FactorImpact.factor_id, ImpactCategory.code, FactorImpact.value)
            .join(ImpactCategory, ImpactCategory.id == FactorImpact.impact_category_id)
            .where(
                FactorImpact.factor_id.in_(factor_ids), ImpactCategory.code.in_(codes)
            )
        )
    }

    flows: list[FlowImpact] = []
    totals = dict.fromkeys(codes, 0.0)
    with_value = Counter[str]()
    missing = {code: Counter[str]() for code in codes}
    for a in activities:
        m = mappings.get(a.id)
        quantity, unit = activity_unit(a)
        factor = factors.get(m.chosen_factor_id) if m and m.chosen_factor_id else None
        conversion: float | None = None
        if factor is not None and unit is not None:
            if unit == factor.unit:
                conversion = 1.0
            else:
                c = conversion_for(session, m, factor)
                conversion = c.factor if c else None
        converted = (
            quantity * conversion
            if quantity is not None and conversion is not None
            else None
        )
        flow = FlowImpact(a, factor, quantity, unit, conversion, converted)
        flow.allocation_share = shares.get(a.stage_id, 1.0)
        blocker = _blocker(m, quantity, conversion is not None)
        for code in codes:
            value = values.get((factor.id, code)) if factor else None
            flow.factor_values[code] = value
            reason = blocker or (NO_VALUE if value is None else None)
            if reason:
                flow.impacts[code] = None
                flow.missing[code] = reason
                missing[code][reason] += 1
                continue
            impact = converted * value * flow.allocation_share  # type: ignore[operator]
            totals[code] += impact
            flow.impacts[code] = impact / dp.reference_amount
            with_value[code] += 1
        flows.append(flow)

    return LciaResult(
        datapoint=dp,
        categories=[
            CategoryTotal(
                category=c,
                total=totals[c.code],
                per_fu=totals[c.code] / dp.reference_amount,
                coverage=Coverage(
                    len(activities), with_value[c.code], dict(missing[c.code])
                ),
            )
            for c in categories
        ],
        flows=flows,
        process_names=dict(
            session.execute(
                select(Process.id, Process.name).where(Process.datapoint_id == dp.id)
            ).all()
        ),
        warnings=_reference_warnings(session, dp),
    )


def _reference_warnings(session: Session, dp: Datapoint) -> list[str]:
    """文件里的换算系数（Conversion 列）和 Goal & Scope 的参考流数量不一致时提醒（不阻止计算）。"""
    warnings = []
    for f in session.scalars(
        select(SourceFile).where(SourceFile.datapoint_id == dp.id)
    ):
        ref = (f.profile or {}).get("reference_flow") or {}
        expected = ref.get("conversion_factor")
        if expected and abs(expected - dp.reference_amount) > 1e-9 * abs(expected):
            # 12/15 用户：原来的英文太绕（“converts one … into 143.887 functional units, but …”）→ 直说两个数各是什么、
            # 结果用的是哪一个、想换怎么做；页面上可以关掉
            warnings.append(
                f"{f.filename} says 1 {ref.get('name') or 'reference flow'} = {expected:g}"
                f" functional units. Results here divide by the reference amount in the goal and"
                f" scope ({dp.reference_amount:g}); change it there if the file's figure is the"
                f" one you want."
            )
    return warnings
