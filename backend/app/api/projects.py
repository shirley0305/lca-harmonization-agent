"""项目和 datapoint 接口（FR-01）：列出、新建。

datapoint = 一份 LCA（如一个合同）；之后上传的文件、抽取的活动、因子匹配、结果都挂在它下面。
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.errors import api_error
from app.api.types import UtcDatetime
from app.audit import record
from app.auth import CurrentUser, require_editor
from app.db import SessionDep
from app.models import Datapoint, Project, UserRole
from app.study_delete import delete_datapoint

router = APIRouter(prefix="/api/v1", tags=["projects"])


# ---- 请求 / 响应的格式（pydantic 模型，类似 Java 的 DTO）----


class NameIn(BaseModel):
    # strip 后至少 1 个字：只填空格也不行
    name: str = Field(min_length=1, max_length=200)

    def clean_name(self) -> str:
        return self.name.strip()


class ProjectOut(BaseModel):
    id: int
    name: str
    created_at: UtcDatetime
    datapoint_count: int


class DatapointOut(BaseModel):
    id: int
    project_id: int
    name: str
    # Goal & Scope 是否已填完（功能单位、参考流、阶段、指标都有）→ 给 Dashboard / 步骤条用
    goal_scope_complete: bool


def datapoint_out(dp: Datapoint) -> DatapointOut:
    complete = bool(
        dp.functional_unit
        and dp.reference_amount
        and dp.reference_unit
        and dp.stages
        and dp.impact_categories
    )
    return DatapointOut(
        id=dp.id, project_id=dp.project_id, name=dp.name, goal_scope_complete=complete
    )


def blank_name():
    return api_error(422, "invalid_input", "name: must not be blank")


# ---- 接口 ----


@router.get("/projects", response_model=list[ProjectOut])
def list_projects(session: SessionDep):
    counts = (
        select(Datapoint.project_id, func.count().label("n"))
        .group_by(Datapoint.project_id)
        .subquery()
    )
    rows = session.execute(
        select(Project, func.coalesce(counts.c.n, 0))
        .outerjoin(counts, counts.c.project_id == Project.id)
        .order_by(Project.id)
    ).all()
    return [
        ProjectOut(id=p.id, name=p.name, created_at=p.created_at, datapoint_count=n)
        for p, n in rows
    ]


@router.post(
    "/projects",
    response_model=ProjectOut,
    status_code=201,
    dependencies=[Depends(require_editor)],
)
def create_project(body: NameIn, session: SessionDep):
    if not body.clean_name():
        return blank_name()
    project = Project(name=body.clean_name())
    session.add(project)
    session.commit()
    return ProjectOut(
        id=project.id,
        name=project.name,
        created_at=project.created_at,
        datapoint_count=0,
    )


@router.get("/projects/{project_id}/datapoints", response_model=list[DatapointOut])
def list_datapoints(project_id: int, session: SessionDep):
    project = session.get(Project, project_id)
    if project is None:
        return api_error(404, "project_not_found", f"Project {project_id} not found.")
    datapoints = session.scalars(
        select(Datapoint)
        .where(Datapoint.project_id == project_id)
        .order_by(Datapoint.id)
    )
    return [datapoint_out(dp) for dp in datapoints]


@router.post(
    "/projects/{project_id}/datapoints",
    response_model=DatapointOut,
    status_code=201,
    dependencies=[Depends(require_editor)],
)
def create_datapoint(project_id: int, body: NameIn, session: SessionDep):
    if session.get(Project, project_id) is None:
        return api_error(404, "project_not_found", f"Project {project_id} not found.")
    if not body.clean_name():
        return blank_name()
    dp = Datapoint(project_id=project_id, name=body.clean_name())
    session.add(dp)
    session.commit()
    return datapoint_out(dp)


class DeleteIn(BaseModel):
    # 要输入研究名称确认（像 GitHub 删仓库）：防止点错
    confirm_name: str = Field(max_length=200)


class DeletedOut(BaseModel):
    datapoint_id: int
    activities_deleted: int


@router.delete("/datapoints/{datapoint_id}", response_model=DeletedOut)
def delete_datapoint_endpoint(
    datapoint_id: int, body: DeleteIn, session: SessionDep, user: CurrentUser
):
    """删除一份研究和它的全部数据（12/15）。只有管理员能删；confirm_name 要和研究名称一样。"""
    if user.role != UserRole.ADMIN:
        return api_error(
            403, "not_allowed", "Only an administrator can delete a study."
        )
    dp = session.get(Datapoint, datapoint_id)
    if dp is None:
        return api_error(
            404, "datapoint_not_found", f"Datapoint {datapoint_id} not found."
        )
    if body.confirm_name.strip() != dp.name:
        return api_error(
            422,
            "name_mismatch",
            "Type the study's name exactly to confirm the deletion.",
        )
    name, project_id = dp.name, dp.project_id
    counts = delete_datapoint(session, dp)
    record(
        session,
        "datapoint",
        datapoint_id,
        "delete",
        {"name": name, "project_id": project_id, **counts},
        None,
    )
    session.commit()
    return DeletedOut(
        datapoint_id=datapoint_id, activities_deleted=counts["activities"]
    )
