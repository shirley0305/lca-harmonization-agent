"""不确定性分析接口（FR-34）。计算在 app/uncertainty.py。

- GET /api/v1/datapoints/{id}/uncertainty?category=gwp100
  95% 范围、分布（直方图）、每条 flow 的 DQR 分和对范围宽度的贡献
  （category 不写 = GWP100，没有时取 Goal & Scope 第一个指标）
"""

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select

from app.api.data_quality import activity_ratings
from app.api.errors import api_error
from app.db import SessionDep
from app.lcia import GoalScopeIncomplete, calculate
from app.models import Activity, Datapoint
from app.uncertainty import BASIC_FACTOR, DEFAULT_SCORE, analyse

router = APIRouter(prefix="/api/v1", tags=["uncertainty"])


class BinOut(BaseModel):
    low: float
    high: float
    runs: int


class FlowSpreadOut(BaseModel):
    activity_id: int
    name: str
    value: float  # 每功能单位
    share: float
    scores: dict[str, int | None]  # 维度 → 分（None = 没有分，按默认分算）
    spread_share: float  # 对范围宽度的贡献


class UncertaintyOut(BaseModel):
    datapoint_id: int
    category: str
    total: float
    low: float
    median: float
    high: float
    runs: int
    histogram: list[BinOut]
    flows: list[FlowSpreadOut]
    flows_defaulted: int
    default_score: int
    basic_factor: float


@router.get("/datapoints/{datapoint_id}/uncertainty", response_model=UncertaintyOut)
def get_uncertainty(
    datapoint_id: int, session: SessionDep, category: str | None = None
):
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
    code = category or ("gwp100" if "gwp100" in codes else codes[0])
    if code not in codes:
        return api_error(
            422,
            "unknown_impact_category",
            f"'{code}' is not one of the impact categories in the goal and scope.",
        )
    activities = list(
        session.scalars(select(Activity).where(Activity.datapoint_id == dp.id))
    )
    u = analyse(result, code, activity_ratings(session, dp, activities))
    return UncertaintyOut(
        datapoint_id=dp.id,
        category=code,
        total=u.total,
        low=u.low,
        median=u.median,
        high=u.high,
        runs=u.runs,
        histogram=[BinOut(low=a, high=b, runs=n) for a, b, n in u.histogram],
        flows=[
            FlowSpreadOut(
                activity_id=f.activity_id,
                name=f.name,
                value=f.value,
                share=f.share,
                scores=f.scores,
                spread_share=f.spread_share,
            )
            for f in u.flows
        ],
        flows_defaulted=u.flows_defaulted,
        default_score=DEFAULT_SCORE,
        basic_factor=BASIC_FACTOR,
    )
