"""Agent 运行的任务队列（12/23，11 号计划：Redis 任务队列——重试、幂等）。

没设 REDIS_URL：和以前一样，后端进程里用 FastAPI 的 BackgroundTasks 跑（app/api/runs.py）。
设了：接口只把“跑第几号运行”放进 Redis 队列（rq），由单独的 worker 进程取出来跑：
    docker compose 里的 worker 服务；本机：uv run rq worker --with-scheduler --path backend cradle
    （--with-scheduler：重试要隔 10 秒、60 秒再跑，到点放回队列靠它）

为什么要队列（BackgroundTasks 的三个短板）：
1. 后端一重启（部署新版本、崩溃），正在跑的运行就丢了，只能标成失败（runner.fail_interrupted_runs）
   → 现在任务在 Redis 里排着，后端重启不影响 worker；后端启动时只清理“队列里已经没有”的运行
2. 一次运行要一两分钟、调用很多次模型，和网页请求挤在同一个进程里
   → worker 是另一个进程（可以开几个），后端只管接请求
3. worker 自己中途死掉（被杀、机器重启）：rq 发现任务被丢下了，还有重试次数就重新放回队列（Retry(max=2)）；
   次数用完才标失败（_mark_failed）

幂等（同一件事做两次，结果和做一次一样）：
- 任务 id 固定为 agent-run-<运行号>；放之前查一下，已经在排 / 在跑就不再放（rq 自己不按 id 去重）
- worker 开始前看运行状态：已经完成 / 失败的不再跑（比如重试和人工重放撞在一起）
- 重跑一次是安全的：流水线最后一步才写结果（之前只更新进度），被打断的那次什么都没留下
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime

from rq import Callback, Queue, Retry
from rq.job import Job, JobStatus
from sqlalchemy.orm import Session

from app.agent.llm import LLMClient, llm_from_env
from app.agent.llm_cache import cached
from app.agent.runner import ACTIVE, execute_run
from app.agent.tracing import TracingLLM
from app.db import SessionLocal
from app.models import AgentRun, RunStatus
from app.redis_conn import redis_client

logger = logging.getLogger(__name__)
QUEUE = "cradle"
RETRIES = 2  # worker 中途死掉时最多再跑两次（隔 10 秒、60 秒）
JOB_TIMEOUT = 30 * 60  # 一次运行最多 30 分钟（几百条活动约 3 分钟）
LIVE = (JobStatus.QUEUED, JobStatus.STARTED, JobStatus.DEFERRED, JobStatus.SCHEDULED)

# worker 里怎么拿数据库会话和模型：测试里换成内存数据库和假模型
session_factory: Callable[[], Session] = SessionLocal
llm_factory: Callable[[], LLMClient] = llm_from_env


def job_id(run_id: int) -> str:
    return f"agent-run-{run_id}"


def queue() -> Queue | None:
    client = redis_client()
    return Queue(QUEUE, connection=client) if client is not None else None


def enqueue_run(run_id: int, only_missing: bool) -> bool:
    """放进队列；没设 Redis → False（调用方照旧用 BackgroundTasks）。"""
    q = queue()
    if q is None:
        return False
    # 幂等：rq 不会按任务 id 去重（同一个 id 放两次，队列里就有两份）→ 已经在排 / 在跑的不再放
    existing = Job.fetch_many([job_id(run_id)], connection=q.connection)[0]
    if existing is not None and existing.get_status() in LIVE:
        return True
    q.enqueue(
        run_job,
        run_id,
        only_missing,
        job_id=job_id(run_id),
        retry=Retry(max=RETRIES, interval=[10, 60]),
        job_timeout=JOB_TIMEOUT,
        result_ttl=24 * 3600,
        failure_ttl=7 * 24 * 3600,
        on_failure=Callback(_mark_failed),
    )
    return True


def run_job(run_id: int, only_missing: bool) -> str:
    """worker 里执行：已经结束的运行不再跑（幂等）；被打断后重跑时进度从 0 开始。"""
    with session_factory() as session:
        run = session.get(AgentRun, run_id)
        if run is None or run.status not in ACTIVE:
            return "skipped"
        if run.status == RunStatus.RUNNING:  # 上一次的 worker 跑到一半死了，这是重试
            run.processed = 0
            run.error = None
            session.commit()
        datapoint_id = run.datapoint_id
    llm = TracingLLM(cached(llm_factory()), session_factory, datapoint_id, run_id)
    execute_run(run_id, session_factory, llm, only_missing)
    return "done"


def _mark_failed(job: Job, connection, exc_type, exc_value, traceback) -> None:
    """rq 认定任务失败时调用（任务里抛了错、或 worker 死掉丢下了它）。还有重试次数 → 先不动，等重跑。"""
    if job.retries_left:
        return
    run_id = job.args[0]
    with session_factory() as session:
        run = session.get(AgentRun, run_id)
        if run is not None and run.status in ACTIVE:
            run.status = RunStatus.FAILED
            run.error = f"The worker could not finish this run: {exc_type.__name__}"[
                :1000
            ]
            run.finished_at = datetime.now(UTC)
            session.commit()
    logger.error("Agent run %s failed in the queue: %s", run_id, exc_value)


def live_run_ids() -> set[int]:
    """队列里还在排或正在跑的运行（后端启动时不把它们标成失败）。没设 Redis → 空。"""
    q = queue()
    if q is None:
        return set()
    ids = set(q.get_job_ids()) | set(q.started_job_registry.get_job_ids())
    ids |= set(q.deferred_job_registry.get_job_ids()) | set(
        q.scheduled_job_registry.get_job_ids()
    )
    out = set()
    for job in Job.fetch_many(sorted(ids), connection=q.connection):
        if (
            job is not None
            and job.get_status() in LIVE
            and job.id.startswith("agent-run-")
        ):
            out.add(int(job.id.removeprefix("agent-run-")))
    return out
