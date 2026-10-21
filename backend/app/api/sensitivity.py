"""敏感性分析接口（S5，FR-31，UC-14）。计算在 app/sensitivity.py。

- GET /api/v1/datapoints/{id}/sensitivity?category=gwp100&top=10
  算进结果的 flow 里，换成 Agent 其他建议后总量变化最大的 N 条（category 不写 = Goal & Scope 第一个指标）
- GET /api/v1/datapoints/{id}/sensitivity/{activity_id}
  一条 flow：每个候选因子在每个指标下的 flow 影响、总量和变化（FR-31 验收：每个指标都显示）
"""

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.api.errors import api_error
from app.api.mappings import FactorOut, factor_out
from app.db import SessionDep
from app.lcia import GoalScopeIncomplete, LciaResult, calculate
from app.models import Datapoint
from app.sensitivity import FlowSensitivity, flow_sensitivity, most_sensitive

router = APIRouter(prefix="/api/v1", tags=["sensitivity"])


class OptionResultOut(BaseModel):
    flow_value: float | None  # 每功能单位
    total: float | None  # 每功能单位
    change: float | None  # 0.1 = +10%
    missing: str | None


class OptionOut(BaseModel):
    factor: FactorOut
    current: bool
    rank: int | None
    confidence: float | None
    conversion: float | None
    results: dict[str, OptionResultOut]  # 指标代码 → 结果


class CategoryRef(BaseModel):
    code: str
    name: str
    unit: str
    total: float  # 现在的总量（每功能单位）


class FlowSensitivityOut(BaseModel):
    activity_id: int
    name: str
    stage: str
    quantity: float | None
    unit: str | None
    counted: bool  # 现在算进了结果
    swing: dict[str, float]  # 指标代码 → 换因子后总量最大变化（绝对值）
    options: list[OptionOut]


class SensitivityOut(BaseModel):
    datapoint_id: int
    category: str
    categories: list[CategoryRef]
    flows: list[FlowSensitivityOut]


class FlowDetailOut(FlowSensitivityOut):
    categories: list[CategoryRef]


def _calculate(datapoint_id: int, session):
    """算好 LCIA 结果；出错时返回错误响应（调用方判断类型）。"""
    dp = session.get(Datapoint, datapoint_id)
    if dp is None:
        return api_error(
            404, "datapoint_not_found", f"Datapoint {datapoint_id} not found."
        )
    try:
        return calculate(session, dp)
    except GoalScopeIncomplete:
        return api_error(
            409,
            "goal_scope_incomplete",
            "Set the functional unit, reference amount and impact categories"
            " in Goal & Scope first.",
        )


def _categories(result: LciaResult) -> list[CategoryRef]:
    return [
        CategoryRef(
            code=c.category.code,
            name=c.category.name,
            unit=c.category.unit,
            total=c.per_fu,
        )
        for c in result.categories
    ]


def _flow_out(result: LciaResult, fs: FlowSensitivity) -> FlowSensitivityOut:
    a = fs.flow.activity
    stages = {s.id: s.name for s in result.datapoint.stages}
    return FlowSensitivityOut(
        activity_id=a.id,
        name=a.raw_name,
        stage=stages.get(a.stage_id, "No stage"),
        quantity=fs.flow.quantity,
        unit=fs.flow.unit,
        counted=fs.counted,
        swing={c.category.code: fs.swing(c.category.code) for c in result.categories},
        options=[
            OptionOut(
                factor=factor_out(o.factor),
                current=o.current,
                rank=o.rank,
                confidence=o.confidence,
                conversion=o.conversion,
                results={
                    code: OptionResultOut(
                        flow_value=r.flow_value,
                        total=r.total,
                        change=r.change,
                        missing=r.missing,
                    )
                    for code, r in o.results.items()
                },
            )
            for o in fs.options
        ],
    )


@router.get("/datapoints/{datapoint_id}/sensitivity", response_model=SensitivityOut)
def get_sensitivity(
    datapoint_id: int,
    session: SessionDep,
    category: str | None = None,
    top: int = Query(10, ge=1, le=100),
):
    result = _calculate(datapoint_id, session)
    if not isinstance(result, LciaResult):
        return result
    codes = [c.category.code for c in result.categories]
    code = category or codes[0]
    if code not in codes:
        return api_error(
            422,
            "unknown_impact_category",
            f"'{code}' is not one of the impact categories in the goal and scope.",
        )
    flows = most_sensitive(session, result, code, top)
    return SensitivityOut(
        datapoint_id=datapoint_id,
        category=code,
        categories=_categories(result),
        flows=[_flow_out(result, fs) for fs in flows],
    )


@router.get(
    "/datapoints/{datapoint_id}/sensitivity/{activity_id}",
    response_model=FlowDetailOut,
)
def get_flow_sensitivity(datapoint_id: int, activity_id: int, session: SessionDep):
    result = _calculate(datapoint_id, session)
    if not isinstance(result, LciaResult):
        return result
    flow = next((f for f in result.flows if f.activity.id == activity_id), None)
    if flow is None:
        return api_error(
            404,
            "activity_not_found",
            f"Activity {activity_id} is not in datapoint {datapoint_id}.",
        )
    fs = flow_sensitivity(session, result, flow)
    if fs is None:
        return api_error(
            409,
            "no_factor_options",
            "This flow has no chosen factor and no agent suggestions yet."
            " Run Match emission factors first.",
        )
    return FlowDetailOut(
        categories=_categories(result), **_flow_out(result, fs).model_dump()
    )
