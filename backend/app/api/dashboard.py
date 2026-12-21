"""Dashboard（M7，FR-32）：每个 datapoint 一行——在 LCA 四步里走到哪了、主要结果是多少。

FR-32 验收：Dashboard 上的数字要和各 datapoint 自己页面上的一致。所以这里不另算：
- ① Goal & Scope：和 StudyBar 的“已设置”标记同一个判断（projects.datapoint_out）
- ② 清单：活动条数、导入的文件数（导入页）
- ③ 因子：有映射的、已审核的（approved / rejected）、待审的（suggested）——和审核页的计数同一个定义
- ④ 结果：直接调用结果页用的 lcia.calculate；显示 GWP100（#21 要求），Goal & Scope 没选 GWP100 时用第一个指标

“下一步”告诉研究员这份 LCA 卡在哪一步，页面上点 Open 就跳过去。
"""

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.projects import datapoint_out
from app.db import SessionDep
from app.factor_import import GWP100
from app.lcia import GoalScopeIncomplete, calculate
from app.models import (
    Activity,
    Datapoint,
    EfMapping,
    MappingStatus,
    Project,
    SourceFile,
)

router = APIRouter(prefix="/api/v1", tags=["dashboard"])

# 下一步（页面上的步骤）
GOAL_SCOPE, UPLOAD, MATCH, REVIEW, RESULTS = (
    "goal_scope",
    "upload",
    "match",
    "review",
    "results",
)


class Headline(BaseModel):
    code: str  # 指标代码：GWP100；Goal & Scope 没选它时是第一个指标
    name: str
    unit: str  # 指标单位，如 kg CO2-eq
    per_fu: float  # 每功能单位
    reference_unit: str | None  # 功能单位的单位，如 m2*man-day
    flows: int  # 一共几条 flow
    counted: int  # 算进结果的几条（覆盖率 = counted / flows）


class DashboardRow(BaseModel):
    project_id: int
    project_name: str
    datapoint_id: int
    datapoint_name: str
    # ① Goal & Scope
    goal_scope_complete: bool
    functional_unit: str | None
    # ② 清单
    files: int
    activities: int
    classified: int = (
        0  # 有类别的活动（12/16：匹配挪到第 ③ 步后，Inventory 这一步做完 = 全部分好类）
    )
    # ③ 因子（审核页的口径）
    matched: int  # 有映射（Agent 给过建议或研究员选过）
    reviewed: int  # approved + rejected
    to_review: int  # suggested
    # ④ 结果（算不出时为 None）
    headline: Headline | None
    next_step: str  # goal_scope / upload / match / review / results


@router.get("/dashboard", response_model=list[DashboardRow])
def dashboard(session: SessionDep):
    files = dict(
        session.execute(
            select(SourceFile.datapoint_id, func.count()).group_by(
                SourceFile.datapoint_id
            )
        ).all()
    )
    activities = dict(
        session.execute(
            select(Activity.datapoint_id, func.count()).group_by(Activity.datapoint_id)
        ).all()
    )
    classified = dict(
        session.execute(
            select(Activity.datapoint_id, func.count())
            .where(Activity.category.is_not(None))
            .group_by(Activity.datapoint_id)
        ).all()
    )
    statuses: dict[int, dict[str, int]] = {}
    for dp_id, status, n in session.execute(
        select(Activity.datapoint_id, EfMapping.status, func.count())
        .join(EfMapping, EfMapping.activity_id == Activity.id)
        .group_by(Activity.datapoint_id, EfMapping.status)
    ):
        statuses.setdefault(dp_id, {})[str(status)] = n

    rows = []
    for dp, project in session.execute(
        select(Datapoint, Project)
        .join(Project, Project.id == Datapoint.project_id)
        .order_by(Project.id, Datapoint.id)
    ):
        s = statuses.get(dp.id, {})
        reviewed = s.get(MappingStatus.APPROVED, 0) + s.get(MappingStatus.REJECTED, 0)
        to_review = s.get(MappingStatus.SUGGESTED, 0)
        n_activities = activities.get(dp.id, 0)
        complete = datapoint_out(dp).goal_scope_complete
        headline = _headline(session, dp) if complete and n_activities else None
        # 12/21 用户：导入应该是一开始做的事 → 没有活动时先导入（Matrix 会把阶段、功能单位换算、分摊填进
        # Goal & Scope），导入后再回 Goal & Scope 检查；侧栏仍按 ISO 四步的顺序
        if not n_activities:
            step = UPLOAD
        elif not complete:
            step = GOAL_SCOPE
        elif reviewed + to_review < n_activities:
            step = MATCH  # 还有活动没有匹配结果
        elif to_review:
            step = REVIEW
        else:
            step = RESULTS
        rows.append(
            DashboardRow(
                project_id=project.id,
                project_name=project.name,
                datapoint_id=dp.id,
                datapoint_name=dp.name,
                goal_scope_complete=complete,
                functional_unit=dp.functional_unit,
                files=files.get(dp.id, 0),
                activities=n_activities,
                classified=classified.get(dp.id, 0),
                matched=reviewed + to_review,
                reviewed=reviewed,
                to_review=to_review,
                headline=headline,
                next_step=step,
            )
        )
    return rows


def _headline(session, dp: Datapoint) -> Headline | None:
    """主要结果：GWP100（没选就用第一个指标），用结果页同一个函数算。"""
    try:
        result = calculate(session, dp)
    except GoalScopeIncomplete:
        return None
    if not result.categories:
        return None
    first = next(
        (c for c in result.categories if c.category.code == GWP100["code"]),
        result.categories[0],
    )
    return Headline(
        code=first.category.code,
        name=first.category.name,
        unit=first.category.unit,
        per_fu=first.per_fu,
        reference_unit=dp.reference_unit,
        flows=first.coverage.flows,
        counted=first.coverage.with_value,
    )
