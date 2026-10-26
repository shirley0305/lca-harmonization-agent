"""结果接口（M4，#11）：一个 datapoint 的多指标 LCIA 结果。

GET /api/v1/datapoints/{id}/results
    Goal & Scope 选的每个指标：总量、每功能单位、覆盖率（有值的 flow 占比 + 缺值原因）；
    清单按 阶段 → 过程 → flow 分组，每组带小计（每功能单位）。

请求时现算、不存结果：几十到几百条 flow 很快；改了审核结果马上生效，也不用多一张表。
计算本身在 app/lcia.py。
"""

from fastapi import APIRouter
from pydantic import BaseModel

from app.api.errors import api_error
from app.db import SessionDep
from app.lcia import FlowImpact, GoalScopeIncomplete, calculate
from app.models import Datapoint

router = APIRouter(prefix="/api/v1", tags=["results"])


class CoverageOut(BaseModel):
    flows: int
    with_value: int
    share: float  # 0–1
    missing: dict[str, int]  # 原因 → 条数（见 app/lcia.py 顶部的原因代码）


class CategoryOut(BaseModel):
    code: str
    method: str
    name: str
    unit: str
    total: float  # 整个参考流的总量
    per_fu: float  # 每功能单位
    coverage: CoverageOut


class FactorBrief(BaseModel):
    id: int
    code: str
    name: str
    unit: str
    source: str


class FlowOut(BaseModel):
    activity_id: int
    name: str
    flow_type: str | None
    category: str | None  # Tier 2 类别（#7 分类）
    quantity: float | None
    unit: str | None
    factor: FactorBrief | None
    conversion_factor: float | None  # 1 活动单位 = ? 因子单位
    converted_quantity: float | None
    allocation_share: float  # 所在阶段的分摊份额；不分摊 = 1
    impacts: dict[str, float | None]  # 指标代码 → 每功能单位；算不出为 None
    missing: dict[str, str]  # 指标代码 → 原因


class ProcessGroup(BaseModel):
    id: int | None
    name: str
    totals: dict[str, float]  # 指标代码 → 每功能单位小计（只加有值的 flow）
    flows: list[FlowOut]


class StageGroup(BaseModel):
    id: int | None  # 对不上 Goal & Scope 阶段的活动放在 id 为空的一组，排最后
    name: str
    totals: dict[str, float]
    processes: list[ProcessGroup]


class ResultsOut(BaseModel):
    datapoint_id: int
    functional_unit: str | None
    reference_amount: float
    reference_unit: str | None
    categories: list[CategoryOut]
    stages: list[StageGroup]
    warnings: list[str]


def _flow_out(f: FlowImpact) -> FlowOut:
    a = f.activity
    return FlowOut(
        activity_id=a.id,
        name=a.raw_name,
        flow_type=a.flow_type,
        category=a.category,
        quantity=f.quantity,
        unit=f.unit,
        factor=(
            FactorBrief(
                id=f.factor.id,
                code=f.factor.code,
                name=f.factor.name,
                unit=f.factor.unit,
                source=f.factor.source.name,
            )
            if f.factor
            else None
        ),
        conversion_factor=f.conversion_factor,
        converted_quantity=f.converted_quantity,
        allocation_share=f.allocation_share,
        impacts=f.impacts,
        missing=f.missing,
    )


def _sum(flows: list[FlowOut], codes: list[str]) -> dict[str, float]:
    return {c: sum(f.impacts[c] or 0.0 for f in flows) for c in codes}


@router.get("/datapoints/{datapoint_id}/results", response_model=ResultsOut)
def get_results(datapoint_id: int, session: SessionDep):
    dp = session.get(Datapoint, datapoint_id)
    if dp is None:
        return api_error(
            404, "datapoint_not_found", f"Datapoint {datapoint_id} not found."
        )
    try:
        result = calculate(session, dp)
    except GoalScopeIncomplete:
        return api_error(
            409,
            "goal_scope_incomplete",
            "Set the functional unit, reference amount and impact categories"
            " in Goal & Scope first.",
        )
    codes = [c.category.code for c in result.categories]

    # 阶段 → 过程 → flow（保持 Goal & Scope 的阶段顺序、文件里的行顺序）
    stage_order: list[int | None] = [s.id for s in dp.stages]
    grouped: dict[int | None, dict[int | None, list[FlowOut]]] = {
        sid: {} for sid in stage_order
    }
    for f in result.flows:
        sid = f.activity.stage_id if f.activity.stage_id in grouped else None
        grouped.setdefault(sid, {}).setdefault(f.activity.process_id, []).append(
            _flow_out(f)
        )
    if None in grouped and None not in stage_order:
        stage_order.append(None)
    names = {s.id: s.name for s in dp.stages}

    stages = []
    for sid in stage_order:
        processes = [
            ProcessGroup(
                id=pid,
                name=result.process_names.get(pid, "No process")
                if pid
                else "No process",
                totals=_sum(flows, codes),
                flows=flows,
            )
            for pid, flows in grouped[sid].items()
        ]
        stages.append(
            StageGroup(
                id=sid,
                name=names.get(sid, "No stage") if sid else "No stage",
                totals={c: sum(p.totals[c] for p in processes) for c in codes},
                processes=processes,
            )
        )

    return ResultsOut(
        datapoint_id=dp.id,
        functional_unit=dp.functional_unit,
        reference_amount=dp.reference_amount,
        reference_unit=dp.reference_unit,
        categories=[
            CategoryOut(
                code=c.category.code,
                method=c.category.method,
                name=c.category.name,
                unit=c.category.unit,
                total=c.total,
                per_fu=c.per_fu,
                coverage=CoverageOut(
                    flows=c.coverage.flows,
                    with_value=c.coverage.with_value,
                    share=c.coverage.share,
                    missing=c.coverage.missing,
                ),
            )
            for c in result.categories
        ],
        stages=stages,
        warnings=result.warnings,
    )
