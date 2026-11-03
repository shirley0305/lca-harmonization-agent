"""解读接口（M6，#19）：GET /api/v1/datapoints/{id}/interpretation?category=gwp100&top=10

热点（阶段 × Tier 1 / Tier 2 类别）、贡献最大的 flow、完整性（算不出的 flow 和原因、每个指标的覆盖率）。
category 不写时用 Goal & Scope 的第一个指标；计算在 app/lcia.py，解读在 app/interpretation.py。
"""

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.api.errors import api_error
from app.api.results import CoverageOut
from app.db import SessionDep
from app.interpretation import interpret
from app.lcia import GoalScopeIncomplete, calculate
from app.models import Datapoint

router = APIRouter(prefix="/api/v1", tags=["interpretation"])


class CellOut(BaseModel):
    stage: str
    category: str
    value: float  # 每功能单位


class HotspotOut(BaseModel):
    stages: list[str]  # 列
    categories: list[str]  # 行
    cells: list[CellOut]  # 没有值的格子不列出（= 0）


class ContributorOut(BaseModel):
    activity_id: int
    name: str
    stage: str
    category: str | None
    value: float
    share: float  # 0–1


class FlowRef(BaseModel):
    """完整性面板里的一条 flow：页面据此跳到审核页（或导入页）对应的那一行。"""

    activity_id: int
    name: str
    stage: str


class CategoryCoverage(BaseModel):
    code: str
    name: str
    unit: str
    coverage: CoverageOut


class InterpretationOut(BaseModel):
    datapoint_id: int
    category: str
    unit: str
    total: float  # 每功能单位
    tier1: HotspotOut
    tier2: HotspotOut
    ghg: HotspotOut  # 行 = GHG scope（FR-35）
    top_contributors: list[ContributorOut]
    missing: dict[str, list[FlowRef]]  # 原因（见 app/lcia.py）→ flow
    coverage: list[CategoryCoverage]  # 所有选中的指标


@router.get(
    "/datapoints/{datapoint_id}/interpretation", response_model=InterpretationOut
)
def get_interpretation(
    datapoint_id: int,
    session: SessionDep,
    category: str | None = None,
    top: int = Query(10, ge=1, le=100),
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
    by_code = {c.category.code: c for c in result.categories}
    code = category or result.categories[0].category.code
    if code not in by_code:
        return api_error(
            422,
            "unknown_impact_category",
            f"'{code}' is not one of the impact categories in the goal and scope.",
        )
    it = interpret(result, code, top)

    def hotspot(rows, cells) -> HotspotOut:
        return HotspotOut(
            stages=it.stages,
            categories=rows,
            cells=[
                CellOut(stage=c.stage, category=c.category, value=c.value)
                for c in cells
            ],
        )

    return InterpretationOut(
        datapoint_id=dp.id,
        category=code,
        unit=by_code[code].category.unit,
        total=it.total,
        tier1=hotspot(it.tier1, it.tier1_cells),
        tier2=hotspot(it.tier2, it.tier2_cells),
        ghg=hotspot(it.ghg, it.ghg_cells),
        top_contributors=[
            ContributorOut(
                activity_id=c.flow.activity.id,
                name=c.flow.activity.raw_name,
                stage=c.stage,
                category=c.flow.activity.category,
                value=c.value,
                share=c.share,
            )
            for c in it.contributors
        ],
        missing={
            reason: [
                FlowRef(activity_id=f.activity.id, name=f.activity.raw_name, stage=s)
                for f, s in flows
            ]
            for reason, flows in it.missing.items()
        },
        coverage=[
            CategoryCoverage(
                code=c.category.code,
                name=c.category.name,
                unit=c.category.unit,
                coverage=CoverageOut(
                    flows=c.coverage.flows,
                    with_value=c.coverage.with_value,
                    share=c.coverage.share,
                    missing=c.coverage.missing,
                ),
            )
            for c in result.categories
        ],
    )
