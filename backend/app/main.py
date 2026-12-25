"""CRADLE（Comprehensive Reasoning Agent for Data-driven Life-cycle Evaluation）后端入口。

本地启动（在项目根目录运行）：
    uv run uvicorn app.main:app --reload --app-dir backend
"""

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError

from app.agent import otel
from app.agent.runner import fail_interrupted_runs
from app.api import (
    ai_evaluation,
    ask,
    ask_conversations,
    ask_feedback,
    auth,
    dashboard,
    data_checks,
    data_quality,
    derivation,
    export,
    factors,
    files,
    goal_scope,
    interpretation,
    inventory,
    mappings,
    memory,
    process_map,
    projects,
    report,
    results,
    runs,
    scenarios,
    sensitivity,
    uncertainty,
    users,
)
from app.api.errors import api_error, validation_error_handler
from app.auth import AuthError, current_user
from app.db import SessionLocal
from app.jobs import live_run_ids
from app.rate_limit import RateLimited

logger = logging.getLogger(__name__)


def _queued_runs() -> set[int]:
    """12/23：Redis 队列里还在排 / 正在跑的运行（worker 在跑，不算被打断）。Redis 连不上就当没有。"""
    try:
        return live_run_ids()
    except Exception:
        logger.warning(
            "Could not read the job queue; treating queued runs as interrupted",
            exc_info=True,
        )
        return set()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """服务器启动时执行一次：上次没跑完的 Agent 运行标为失败（不会自己继续）；
    设了 OTLP 地址就开标准追踪（12/18，app/agent/otel.py），关服务器时把剩下的 span 发完。"""
    with SessionLocal() as session:
        fail_interrupted_runs(session, keep=_queued_runs())
    otel.configure()
    yield
    otel.shutdown()


# 创建整个后端应用；title / version 会显示在自动生成的 API 文档页 /docs 上
app = FastAPI(title="CRADLE API", version="0.1.0", lifespan=lifespan)

# 挂上各组接口（每组写在 app/api/ 下的一个文件里）
# 登录接口自己管登录检查（/auth/login 不用登录）；用户管理只给管理员（见 app/api/users.py）
app.include_router(auth.router)
app.include_router(users.router)
# 其余接口都要先登录（NFR-09）；审核人不能做的写操作在各接口上另加 require_editor
SIGNED_IN = [Depends(current_user)]
for module in (
    files,
    projects,
    goal_scope,
    inventory,
    process_map,
    runs,
    mappings,
    memory,
    factors,
    results,
    interpretation,
    sensitivity,
    scenarios,
    uncertainty,
    export,
    dashboard,
    data_checks,
    data_quality,
    derivation,
    memory,
    ask,
    ask_conversations,
    ask_feedback,
    ai_evaluation,
    report,
):
    app.include_router(module.router, dependencies=SIGNED_IN)

# 请求格式不对（缺字段、类型错）时也返回统一的 {code, message}
app.add_exception_handler(RequestValidationError, validation_error_handler)


@app.exception_handler(RateLimited)
async def rate_limited_handler(_request: Request, exc: RateLimited):
    """调用模型的次数超出每小时上限（app/rate_limit.py）：429 + 还要等几秒。"""
    response = api_error(429, "rate_limited", exc.message)
    response.headers["Retry-After"] = str(exc.retry_after)
    return response


@app.exception_handler(AuthError)
async def auth_error_handler(_request: Request, exc: AuthError):
    """没登录（401）、没权限（403）、账号锁定（423）等也按 {code, message} 返回。"""
    return api_error(exc.status, exc.code, exc.message)


@app.get("/api/v1/health")
def health() -> dict[str, str]:
    """健康检查：服务在运行就返回 ok。

    前端、Docker、以后的部署平台都用它确认后端还活着。
    """
    return {"status": "ok"}
