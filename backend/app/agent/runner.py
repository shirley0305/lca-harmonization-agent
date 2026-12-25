"""在后台运行 Agent：接口先建一条 agent_run（queued）立刻返回，流水线在后台跑，前端轮询进度。

为什么放后台：一个 datapoint 几百条活动要问 LLM 十几次，可能要一两分钟；
让浏览器一直等一个请求容易超时，也看不到进度（Detailed Design 第 6 节：202 + 轮询）。
后台任务不能用请求的数据库会话（请求结束就关了），所以自己开一个新会话。
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.graph import run_classification
from app.agent.llm import LLMClient
from app.agent.match_graph import run_matching
from app.models import AgentRun, RunStatus

ACTIVE = (RunStatus.QUEUED, RunStatus.RUNNING)
logger = logging.getLogger(__name__)


def active_run(session: Session, datapoint_id: int) -> AgentRun | None:
    return session.scalar(
        select(AgentRun).where(
            AgentRun.datapoint_id == datapoint_id, AgentRun.status.in_(ACTIVE)
        )
    )


# 每种运行对应哪条流水线（agent_run.kind）
PIPELINES = {"classify": run_classification, "match": run_matching}


def execute_run(
    run_id: int,
    session_factory: Callable[[], Session],
    llm: LLMClient,
    only_missing: bool = False,
) -> None:
    """后台任务：按 run.kind 跑对应的流水线，边跑边更新进度；出错时把运行标为失败，写了一半的结果全部撤销。"""
    try:
        _execute(run_id, session_factory, llm, only_missing)
    finally:
        # LLM 调用记录（TracingLLM）在运行结束、数据库会话关掉以后才写：成功、失败都写
        save = getattr(llm, "save", None)
        if save:
            save()


def _execute(
    run_id: int,
    session_factory: Callable[[], Session],
    llm: LLMClient,
    only_missing: bool,
) -> None:
    with session_factory() as session:
        run = session.get(AgentRun, run_id)
        pipeline = PIPELINES[run.kind]

        def progress(done: int, total: int) -> None:
            run.processed, run.total = done, total
            session.commit()  # 这时只有 run 这一行有改动（结果在最后的 save 节点才写）

        try:
            pipeline(
                session,
                run.datapoint_id,
                llm,
                run=run,
                on_progress=progress,
                only_missing=only_missing,
            )
            session.commit()
        # 后台任务没有调用方接异常：任何错误都要记进运行记录给前端看，并把完整信息打进日志
        except Exception as e:
            logger.exception("Agent run %s failed", run_id)
            session.rollback()
            run = session.get(AgentRun, run_id)
            run.status = RunStatus.FAILED
            run.error = f"{type(e).__name__}: {e}"[:1000]
            run.finished_at = datetime.now(UTC)
            session.commit()


def fail_interrupted_runs(session: Session, keep: set[int] = frozenset()) -> None:
    """服务器重启时，上次没跑完的运行不会再继续：标为失败，免得一直挡住新的运行。
    12/23：用 Redis 队列时，keep = 队列里还在排 / 正在跑的运行（由 worker 跑，后端重启不影响它们），不动。"""
    for run in session.scalars(select(AgentRun).where(AgentRun.status.in_(ACTIVE))):
        if run.id in keep:
            continue
        run.status = RunStatus.FAILED
        run.error = "Interrupted: the server restarted before the run finished."
        run.finished_at = datetime.now(UTC)
    session.commit()
