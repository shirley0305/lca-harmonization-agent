"""① Goal & Scope 接口（M0，FR-25）：读取 / 保存一个 datapoint 的研究定义。

保存时检查（这些不填，后面的步骤就算不出结果——ADVISE 没设功能单位就没有结果，见 02）：
- 功能单位、参考流数量（> 0）和单位必填
- 系统边界至少 1 个阶段，名字不能重复、不能为空
- 至少选 1 个影响指标，而且必须是因子库里有的指标
"""

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.errors import api_error
from app.db import SessionDep
from app.inventory_import import relink_unassigned
from app.models import Activity, Datapoint, ImpactCategory, LifeCycleStage, Process

router = APIRouter(prefix="/api/v1", tags=["goal and scope"])


class ImpactCategoryOut(BaseModel):
    # 允许直接把数据库对象（ImpactCategory）转成这个格式
    model_config = ConfigDict(from_attributes=True)

    code: str
    method: str
    name: str
    unit: str


class GoalScopeIn(BaseModel):
    """PUT 的请求体：研究员在 Goal & Scope 页填的内容。"""

    goal: str | None = None
    functional_unit: str = Field(min_length=1, max_length=200)
    reference_amount: float = Field(gt=0)  # 必须大于 0：所有结果都要除以它
    reference_unit: str = Field(min_length=1, max_length=50)
    stages: list[str] = Field(min_length=1)  # 按顺序
    cut_off_rule: str | None = None
    time_period: str | None = Field(default=None, max_length=100)
    geography: str | None = Field(default=None, max_length=100)
    impact_categories: list[str] = Field(min_length=1)  # 指标代码，如 "gwp100"


class GoalScopeOut(BaseModel):
    """GET / PUT 的返回：没填过的字段是 null / 空列表；complete 表示是否已填完。"""

    datapoint_id: int
    datapoint_name: str
    goal: str | None
    functional_unit: str | None
    reference_amount: float | None
    reference_unit: str | None
    stages: list[str]
    cut_off_rule: str | None
    time_period: str | None
    geography: str | None
    impact_categories: list[str]
    complete: bool


def to_out(dp: Datapoint) -> GoalScopeOut:
    stages = [s.name for s in dp.stages]
    codes = [c.code for c in dp.impact_categories]
    return GoalScopeOut(
        datapoint_id=dp.id,
        datapoint_name=dp.name,
        goal=dp.goal,
        functional_unit=dp.functional_unit,
        reference_amount=dp.reference_amount,
        reference_unit=dp.reference_unit,
        stages=stages,
        cut_off_rule=dp.cut_off_rule,
        time_period=dp.time_period,
        geography=dp.geography,
        impact_categories=codes,
        complete=bool(
            dp.functional_unit
            and dp.reference_amount
            and dp.reference_unit
            and stages
            and codes
        ),
    )


def blank_to_none(value: str | None) -> str | None:
    """可选的文字：只有空格就当作没填。"""
    if value is None or not value.strip():
        return None
    return value.strip()


def replace_stages(session: Session, dp: Datapoint, names: list[str]) -> None:
    """按新的顺序保存阶段：名字相同（不分大小写）的阶段保留原来那一行，只改顺序。

    为什么不整组删掉重建：活动和过程会挂在阶段上（stage_id），删掉重建会让它们断开。
    被删掉的阶段：先把挂在它上面的活动 / 过程的 stage_id 置空（它们留着，等研究员重新归类），再删。
    新加（或加回）的阶段：名字对得上的、没有阶段的活动和过程自动挂上。
    """
    existing = {s.name.lower(): s for s in dp.stages}
    new_list = []
    for name in names:
        stage = existing.pop(name.lower(), None) or LifeCycleStage(name=name)
        stage.name = name  # 大小写可能改了
        new_list.append(stage)

    removed_ids = [s.id for s in existing.values()]
    if removed_ids:
        for model in (Activity, Process):
            session.execute(
                update(model)
                .where(model.stage_id.in_(removed_ids))
                .values(stage_id=None)
            )

    # 先把留下来的阶段的 seq 改成临时的负数，避免和新顺序撞上 (datapoint, seq) 唯一约束
    for stage in dp.stages:
        stage.seq = -stage.id
    session.flush()
    dp.stages = new_list  # 不在新列表里的阶段被删除（delete-orphan）
    for i, stage in enumerate(new_list, start=1):
        stage.seq = i
    session.flush()
    relink_unassigned(session, dp)  # 加回的阶段：之前对不上的活动 / 过程挂回去


def not_found(datapoint_id: int):
    return api_error(404, "datapoint_not_found", f"Datapoint {datapoint_id} not found.")


@router.get("/impact-categories", response_model=list[ImpactCategoryOut])
def list_impact_categories(session: SessionDep):
    """因子库能报告的影响指标（Goal & Scope 页的多选框用）。"""
    return session.scalars(select(ImpactCategory).order_by(ImpactCategory.id)).all()


@router.get("/datapoints/{datapoint_id}/goal-scope", response_model=GoalScopeOut)
def get_goal_scope(datapoint_id: int, session: SessionDep):
    dp = session.get(Datapoint, datapoint_id)
    if dp is None:
        return not_found(datapoint_id)
    return to_out(dp)


@router.put("/datapoints/{datapoint_id}/goal-scope", response_model=GoalScopeOut)
def put_goal_scope(datapoint_id: int, body: GoalScopeIn, session: SessionDep):
    dp = session.get(Datapoint, datapoint_id)
    if dp is None:
        return not_found(datapoint_id)

    # ---- 格式之外的检查（pydantic 管不到的：去空格后是否为空、是否重复、代码是否存在）----
    functional_unit = body.functional_unit.strip()
    reference_unit = body.reference_unit.strip()
    if not functional_unit:
        return api_error(422, "invalid_input", "functional_unit: must not be blank")
    if not reference_unit:
        return api_error(422, "invalid_input", "reference_unit: must not be blank")

    stage_names = [s.strip() for s in body.stages]
    if any(not s for s in stage_names):
        return api_error(422, "invalid_input", "stages: a stage name is blank")
    if len({n.lower() for n in stage_names}) != len(stage_names):
        return api_error(422, "invalid_input", "stages: stage names must be unique")

    codes = list(dict.fromkeys(body.impact_categories))  # 去重、保留顺序
    categories = session.scalars(
        select(ImpactCategory).where(ImpactCategory.code.in_(codes))
    ).all()
    unknown = set(codes) - {c.code for c in categories}
    if unknown:
        return api_error(
            422,
            "unknown_impact_category",
            f"Unknown impact categories: {', '.join(sorted(unknown))}",
        )

    # ---- 保存 ----
    dp.goal = blank_to_none(body.goal)
    dp.functional_unit = functional_unit
    dp.reference_amount = body.reference_amount
    dp.reference_unit = reference_unit
    dp.cut_off_rule = blank_to_none(body.cut_off_rule)
    dp.time_period = blank_to_none(body.time_period)
    dp.geography = blank_to_none(body.geography)

    replace_stages(session, dp, stage_names)

    by_code = {c.code: c for c in categories}
    dp.impact_categories = [by_code[c] for c in codes]

    session.commit()
    session.refresh(dp)
    return to_out(dp)
