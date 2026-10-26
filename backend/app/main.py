"""CRADLE（Comprehensive Reasoning Agent for Data-driven Life-cycle Evaluation）后端入口。

本地启动（在项目根目录运行）：
    uv run uvicorn app.main:app --reload --app-dir backend
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError

from app.agent.runner import fail_interrupted_runs
from app.api import (
    dashboard,
    data_quality,
    export,
    factors,
    files,
    goal_scope,
    interpretation,
    inventory,
    mappings,
    process_map,
    projects,
    results,
    runs,
    sensitivity,
)
from app.api.errors import validation_error_handler
from app.db import SessionLocal


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """服务器启动时执行一次：上次没跑完的 Agent 运行标为失败（不会自己继续）。"""
    with SessionLocal() as session:
        fail_interrupted_runs(session)
    yield


# 创建整个后端应用；title / version 会显示在自动生成的 API 文档页 /docs 上
app = FastAPI(title="CRADLE API", version="0.1.0", lifespan=lifespan)

# 挂上各组接口（每组写在 app/api/ 下的一个文件里）
app.include_router(files.router)
app.include_router(projects.router)
app.include_router(goal_scope.router)
app.include_router(inventory.router)
app.include_router(process_map.router)
app.include_router(runs.router)
app.include_router(mappings.router)
app.include_router(factors.router)
app.include_router(results.router)
app.include_router(interpretation.router)
app.include_router(sensitivity.router)
app.include_router(export.router)
app.include_router(dashboard.router)
app.include_router(data_quality.router)

# 请求格式不对（缺字段、类型错）时也返回统一的 {code, message}
app.add_exception_handler(RequestValidationError, validation_error_handler)


@app.get("/api/v1/health")
def health() -> dict[str, str]:
    """健康检查：服务在运行就返回 ok。

    前端、Docker、以后的部署平台都用它确认后端还活着。
    """
    return {"status": "ok"}
