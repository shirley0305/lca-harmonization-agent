"""因子匹配结果（#8）：每条活动的 Agent 建议，给活动清单显示（审核页 #9 也会用）。

GET /api/v1/datapoints/{id}/mappings
  每条有映射的活动一行：状态、预填的因子（第 1 名，或研究员改过的）、最近一次运行的 Top-3（带理由和置信度）、
  是否“没有合适因子”、是否“没给出建议”（请求失败，重新运行会再试）
"""

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, select

from app.agent.match_graph import NO_SUGGESTION
from app.api.errors import api_error
from app.db import SessionDep
from app.models import (
    Activity,
    Datapoint,
    EfMapping,
    EmissionFactor,
    MappingSuggestion,
    QualityFlag,
)

router = APIRouter(prefix="/api/v1", tags=["mappings"])


class FactorOut(BaseModel):
    id: int
    code: str
    name: str
    unit: str
    geography: str | None
    source: str


class SuggestionOut(BaseModel):
    rank: int
    confidence: float
    reason: str
    factor: FactorOut


class MappingOut(BaseModel):
    activity_id: int
    status: str
    no_suitable_factor: bool
    no_suggestion: bool  # 请求失败、没给出建议
    chosen: FactorOut | None
    suggestions: list[SuggestionOut]  # 最近一次运行的 Top-3


def factor_out(f: EmissionFactor) -> FactorOut:
    return FactorOut(
        id=f.id,
        code=f.code,
        name=f.name,
        unit=f.unit,
        geography=f.geography,
        source=f.source.name,
    )


@router.get("/datapoints/{datapoint_id}/mappings", response_model=list[MappingOut])
def list_mappings(datapoint_id: int, session: SessionDep):
    if session.get(Datapoint, datapoint_id) is None:
        return api_error(
            404, "datapoint_not_found", f"Datapoint {datapoint_id} not found."
        )
    mappings = session.scalars(
        select(EfMapping)
        .join(Activity)
        .where(Activity.datapoint_id == datapoint_id)
        .order_by(EfMapping.activity_id)
    ).all()
    ids = [m.id for m in mappings]
    # 每个映射最近一次运行的编号：只显示这一次的 Top-3（以前运行的建议留着做记录）
    latest = dict(
        session.execute(
            select(
                MappingSuggestion.mapping_id, func.max(MappingSuggestion.agent_run_id)
            )
            .where(MappingSuggestion.mapping_id.in_(ids))
            .group_by(MappingSuggestion.mapping_id)
        ).all()
    )
    flagged = set(
        session.scalars(
            select(QualityFlag.activity_id).where(
                QualityFlag.activity_id.in_([m.activity_id for m in mappings]),
                QualityFlag.type == NO_SUGGESTION,
            )
        )
    )
    factors = {}
    if mappings:
        wanted = {m.chosen_factor_id for m in mappings} | {
            s.factor_id for m in mappings for s in m.suggestions
        }
        factors = {
            f.id: f
            for f in session.scalars(
                select(EmissionFactor).where(EmissionFactor.id.in_(wanted))
            )
        }
    out = []
    for m in mappings:
        chosen = factors.get(m.chosen_factor_id)
        out.append(
            MappingOut(
                activity_id=m.activity_id,
                status=m.status,
                no_suitable_factor=m.no_suitable_factor,
                no_suggestion=m.activity_id in flagged,
                chosen=factor_out(chosen) if chosen else None,
                suggestions=[
                    SuggestionOut(
                        rank=s.rank,
                        confidence=s.confidence,
                        reason=s.reason,
                        factor=factor_out(factors[s.factor_id]),
                    )
                    for s in m.suggestions
                    if s.agent_run_id == latest.get(m.id)
                ],
            )
        )
    return out
