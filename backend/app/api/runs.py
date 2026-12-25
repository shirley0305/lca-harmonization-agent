"""Agent 运行接口：启动（后台跑，立刻返回 202）、查进度；以及类别清单和手动改类别。

POST /api/v1/datapoints/{id}/runs        启动分类或因子匹配（{"kind": "classify" | "match"}）→ 202 + 运行记录
GET  /api/v1/runs/{id}                   查一次运行的状态和进度（前端每秒问一次）
GET  /api/v1/datapoints/{id}/runs/latest?kind=… 这个 datapoint 最近一次（某种）运行（刷新页面后接着显示进度）
GET  /api/v1/categories                  合法的类别名
PATCH /api/v1/activities/{id}            研究员手动改一条活动的类别（写审计日志）
"""

import logging
from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import BaseModel
from redis.exceptions import RedisError
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.agent.classify import CATEGORIES
from app.agent.graph import UNCLASSIFIED
from app.agent.llm import LLMClient, LLMError, llm_from_env
from app.agent.runner import active_run, execute_run
from app.agent.tracing import traced
from app.api.errors import api_error
from app.api.types import UtcDatetime, ghg_out
from app.audit import record
from app.auth import require_editor
from app.db import SessionDep, SessionLocal
from app.ghg_scope import ghg_scope
from app.jobs import enqueue_run
from app.models import Activity, AgentRun, Datapoint, QualityFlag, RunStatus
from app.rate_limit import rate_limit

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["agent"])


# ---- 依赖：测试里换成内存数据库的会话工厂和 FakeLLM ----
# 给的是“工厂”（需要时才调用的函数）：没配置 LLM 时，只有真要启动运行才报错


def get_session_factory() -> Callable[[], Session]:
    return SessionLocal


def get_llm_factory() -> Callable[[], LLMClient]:
    return llm_from_env


SessionFactoryDep = Annotated[Callable[[], Session], Depends(get_session_factory)]
LLMFactoryDep = Annotated[Callable[[], LLMClient], Depends(get_llm_factory)]


class RunIn(BaseModel):
    kind: Literal["classify", "match"] = "classify"  # 分类 / 因子匹配
    # all = 全部重跑；missing = 只补还没有结果的（没分类的 / 没有建议的），已有结果的不动，省 token
    scope: Literal["all", "missing"] = "all"


class RunOut(BaseModel):
    id: int
    datapoint_id: int
    kind: str
    status: str
    model: str | None
    total: int
    processed: int
    tokens: int
    error: str | None
    started_at: UtcDatetime
    finished_at: UtcDatetime | None


def run_out(run: AgentRun) -> RunOut:
    return RunOut(
        id=run.id,
        datapoint_id=run.datapoint_id,
        kind=run.kind,
        status=run.status,
        model=run.model,
        total=run.total,
        processed=run.processed,
        tokens=run.tokens,
        error=run.error,
        started_at=run.started_at,
        finished_at=run.finished_at,
    )


@router.post(
    "/datapoints/{datapoint_id}/runs",
    response_model=RunOut,
    status_code=202,
    # 先查角色再计数：审核人被拒时不占用次数
    dependencies=[Depends(require_editor), rate_limit("agent")],
)
def start_run(
    datapoint_id: int,
    body: RunIn,
    session: SessionDep,
    background: BackgroundTasks,
    session_factory: SessionFactoryDep,
    llm_factory: LLMFactoryDep,
):
    """启动分类：先检查能不能跑，建一条 queued 的运行记录，真正的工作交给后台任务。"""
    if session.get(Datapoint, datapoint_id) is None:
        return api_error(
            404, "datapoint_not_found", f"Datapoint {datapoint_id} not found."
        )
    n = session.scalar(
        select(func.count())
        .select_from(Activity)
        .where(Activity.datapoint_id == datapoint_id)
    )
    if not n:
        return api_error(
            422, "no_activities", "Import activities before running the agent."
        )
    if active_run(session, datapoint_id):
        return api_error(
            409, "run_in_progress", "The agent is already running for this datapoint."
        )
    try:
        llm = llm_factory()
    except LLMError as e:
        return api_error(503, "llm_not_configured", str(e))
    run = AgentRun(datapoint_id=datapoint_id, kind=body.kind, status=RunStatus.QUEUED)
    session.add(run)
    session.commit()
    # 12/23：设了 REDIS_URL → 放进队列，由 worker 进程跑（app/jobs.py）；没设 → 照旧在后端进程里跑
    try:
        if enqueue_run(run.id, body.scope == "missing"):
            return run_out(run)
    except RedisError:  # Redis 连不上：照旧在后端进程里跑，不让运行起不来
        logger.warning(
            "Redis unavailable; running agent run %s in the backend",
            run.id,
            exc_info=True,
        )
    background.add_task(
        execute_run,
        run.id,
        session_factory,
        traced(llm, session, datapoint_id, run.id),  # 每次调用 LLM 记一行（llm_call）
        body.scope == "missing",
    )
    return run_out(run)


@router.get("/runs/{run_id}", response_model=RunOut)
def get_run(run_id: int, session: SessionDep):
    run = session.get(AgentRun, run_id)
    if run is None:
        return api_error(404, "run_not_found", f"Run {run_id} not found.")
    return run_out(run)


@router.get("/datapoints/{datapoint_id}/runs/latest", response_model=RunOut | None)
def latest_run(datapoint_id: int, session: SessionDep, kind: str | None = None):
    """最近一次运行；给了 kind 就只看这一种（分类和匹配的面板各自显示自己的）。"""
    query = select(AgentRun).where(AgentRun.datapoint_id == datapoint_id)
    if kind:
        query = query.where(AgentRun.kind == kind)
    run = session.scalar(query.order_by(AgentRun.id.desc()).limit(1))
    return run_out(run) if run else None


@router.get("/categories", response_model=list[str])
def list_categories():
    return list(CATEGORIES)


class CategoryIn(BaseModel):
    category: str | None  # None = 清空


@router.patch(
    "/activities/{activity_id}",
    response_model=dict,
    dependencies=[Depends(require_editor)],
)
def set_category(activity_id: int, body: CategoryIn, session: SessionDep):
    """研究员手动改类别：只能选清单里的；改了就把“分不出来”的标记去掉。"""
    activity = session.get(Activity, activity_id)
    if activity is None:
        return api_error(
            404, "activity_not_found", f"Activity {activity_id} not found."
        )
    if body.category is not None and body.category not in CATEGORIES:
        return api_error(
            422, "unknown_category", f"'{body.category}' is not a category."
        )
    if activity.category != body.category:
        record(
            session,
            "activity",
            activity.id,
            "set_category",
            {"category": activity.category},
            {"category": body.category},
        )
    activity.category = body.category
    if body.category is not None:
        session.execute(
            delete(QualityFlag).where(
                QualityFlag.activity_id == activity_id, QualityFlag.type == UNCLASSIFIED
            )
        )
    session.commit()
    # GHG scope 按类别现算（FR-35）：一起返回，页面不用重新读整张表
    g = ghg_scope(
        activity.raw_name,
        activity.category,
        activity.std_unit or activity.unit,
        activity.ghg_scope,
    )
    return {
        "id": activity.id,
        "category": activity.category,
        "ghg_scope": ghg_out(g).model_dump() if g else None,
    }
