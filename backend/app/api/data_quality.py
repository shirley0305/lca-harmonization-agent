"""数据质量接口（S1，FR-17）：每条活动 5 个 DQR 维度的分和理由 + 整份研究的加权分；研究员可以改。

- GET /api/v1/datapoints/{id}/data-quality?category=gwp100
  每条活动：5 个维度的分（1 最好 – 5 最差）、理由、来自规则还是研究员；
  summary：按所选指标的贡献加权平均（Goal & Scope 不完整、算不出结果时为空）
- PUT /api/v1/activities/{id}/data-quality  {"temporal": {"score": 2, "reason": "…"}, "reliability": null}
  只改写到的维度；null = 撤销研究员的分，回到规则建议。每次修改写审计日志（同一个事务）

规则和加权方法见 app/dqr.py。
"""

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.errors import api_error
from app.audit import record
from app.db import SessionDep
from app.dqr import DIMENSIONS, Rating, ratings, summarise
from app.lcia import GoalScopeIncomplete, calculate
from app.models import Activity, Datapoint, EfMapping, EmissionFactor, SourceFile

router = APIRouter(prefix="/api/v1", tags=["data quality"])


class RatingOut(BaseModel):
    score: int | None
    reason: str
    by: str  # rule / researcher
    # 规则建议的分和理由：by = rule 时和上面相同；研究员改过时是改之前的建议
    suggested_score: int | None
    suggested_reason: str


class ActivityQuality(BaseModel):
    activity_id: int
    name: str
    stage: str | None
    factor: str | None  # 现在选的因子名（看因子的 3 个维度据此打分）
    factor_geography: str | None
    # 这条 flow 在所选指标下的影响（每功能单位）和占总量的比例；没算进结果或 Goal & Scope 不完整时为空
    impact: float | None = None
    share: float | None = None
    ratings: dict[str, RatingOut]  # 维度 → 分


class DimensionOut(BaseModel):
    score: float | None  # 加权平均
    flows: int  # 参与加权的 flow 条数


class SummaryOut(BaseModel):
    category: str  # 按哪个指标的贡献加权
    dimensions: dict[str, DimensionOut]


class DataQualityOut(BaseModel):
    datapoint_id: int
    dimensions: list[str]
    activities: list[ActivityQuality]
    summary: SummaryOut | None  # Goal & Scope 不完整时为空
    note: str | None = None


class RatingIn(BaseModel):
    score: int = Field(ge=1, le=5)
    reason: str = Field(min_length=3, max_length=500)  # 改分必须写理由（可追溯）


def _out(r: Rating) -> RatingOut:
    rule = r.by == "rule"
    return RatingOut(
        score=r.score,
        reason=r.reason,
        by=r.by,
        suggested_score=r.score if rule else r.suggested_score,
        suggested_reason=r.reason if rule else (r.suggested_reason or ""),
    )


def chosen_factors(
    session: Session, activities: list[Activity]
) -> dict[int, EmissionFactor | None]:
    """活动 id → 现在选的因子（和 LCIA 计算看的是同一个）。"""
    mappings = {
        m.activity_id: m
        for m in session.scalars(
            select(EfMapping).where(
                EfMapping.activity_id.in_([a.id for a in activities])
            )
        )
    }
    ids = {m.chosen_factor_id for m in mappings.values() if m.chosen_factor_id}
    factors = {
        f.id: f
        for f in session.scalars(
            select(EmissionFactor).where(EmissionFactor.id.in_(ids))
        )
    }
    return {
        a.id: factors.get(mappings[a.id].chosen_factor_id) if a.id in mappings else None
        for a in activities
    }


def activity_ratings(
    session: Session, dp: Datapoint, activities: list[Activity]
) -> dict[int, dict[str, Rating]]:
    """每条活动的最终分（规则 + 研究员改过的）。"""
    factors = chosen_factors(session, activities)
    kinds = dict(
        session.execute(
            select(SourceFile.id, SourceFile.kind).where(
                SourceFile.datapoint_id == dp.id
            )
        ).all()
    )
    return {
        a.id: ratings(a, factors[a.id], dp, kinds.get(a.source_file_id))
        for a in activities
    }


def _row(
    a: Activity, dp: Datapoint, factor: EmissionFactor | None, r: dict[str, Rating]
) -> ActivityQuality:
    stage = next((s.name for s in dp.stages if s.id == a.stage_id), a.stage)
    return ActivityQuality(
        activity_id=a.id,
        name=a.raw_name,
        stage=stage,
        factor=factor.name if factor else None,
        factor_geography=factor.geography if factor else None,
        ratings={d: _out(x) for d, x in r.items()},
    )


@router.get("/datapoints/{datapoint_id}/data-quality", response_model=DataQualityOut)
def get_data_quality(
    datapoint_id: int, session: SessionDep, category: str | None = None
):
    dp = session.get(Datapoint, datapoint_id)
    if dp is None:
        return api_error(
            404, "datapoint_not_found", f"Datapoint {datapoint_id} not found."
        )
    activities = list(
        session.scalars(
            select(Activity)
            .where(Activity.datapoint_id == dp.id)
            .order_by(Activity.source_file_id, Activity.source_row, Activity.id)
        )
    )
    by_activity = activity_ratings(session, dp, activities)
    factors = chosen_factors(session, activities)

    summary, note = None, None
    rows = [_row(a, dp, factors[a.id], by_activity[a.id]) for a in activities]
    try:
        result = calculate(session, dp)
    except GoalScopeIncomplete:
        note = (
            "Complete the goal and scope to see the weighted data quality of the study."
        )
    else:
        codes = [c.category.code for c in result.categories]
        code = category or ("gwp100" if "gwp100" in codes else codes[0])
        if code not in codes:
            return api_error(
                422,
                "unknown_impact_category",
                f"'{code}' is not one of the impact categories in the goal and scope.",
            )
        dims = summarise(result, code, by_activity)
        total = next(c.per_fu for c in result.categories if c.category.code == code)
        impacts = {f.activity.id: f.impacts.get(code) for f in result.flows}
        for row in rows:
            row.impact = impacts.get(row.activity_id)
            if row.impact is not None and total:
                row.share = row.impact / total
        summary = SummaryOut(
            category=code,
            dimensions={
                d: DimensionOut(score=s.score, flows=s.flows) for d, s in dims.items()
            },
        )

    return DataQualityOut(
        datapoint_id=dp.id,
        dimensions=list(DIMENSIONS),
        activities=rows,
        summary=summary,
        note=note,
    )


@router.put("/activities/{activity_id}/data-quality", response_model=ActivityQuality)
def set_data_quality(
    activity_id: int, body: dict[str, RatingIn | None], session: SessionDep
):
    a = session.get(Activity, activity_id)
    if a is None:
        return api_error(
            404, "activity_not_found", f"Activity {activity_id} not found."
        )
    unknown = set(body) - set(DIMENSIONS)
    if unknown or not body:
        return api_error(
            422,
            "invalid_input",
            f"Use the dimensions {', '.join(DIMENSIONS)}"
            + (f"; unknown: {', '.join(sorted(unknown))}" if unknown else ""),
        )
    before: dict[str, Any] = dict(a.dqr or {})
    after = dict(before)
    for dim, value in body.items():
        if value is None:
            after.pop(dim, None)
        else:
            after[dim] = {"score": value.score, "reason": value.reason.strip()}
    a.dqr = after or None  # 新对象：让 SQLAlchemy 知道 JSON 列变了
    record(session, "activity", a.id, "data_quality", before or None, after or None)
    session.commit()
    session.refresh(a)
    dp = a.datapoint
    factor = chosen_factors(session, [a])[a.id]
    return _row(a, dp, factor, activity_ratings(session, dp, [a])[a.id])
