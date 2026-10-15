"""LCA Harmonization Agent 后端入口。

本地启动（在项目根目录运行）：
    uv run uvicorn app.main:app --reload --app-dir backend
"""

from fastapi import FastAPI

from app.api import files

# 创建整个后端应用；title / version 会显示在自动生成的 API 文档页 /docs 上
app = FastAPI(title="LCA Harmonization Agent API", version="0.1.0")

# 挂上各组接口（每组写在 app/api/ 下的一个文件里）
app.include_router(files.router)


@app.get("/api/v1/health")
def health() -> dict[str, str]:
    """健康检查：服务在运行就返回 ok。

    前端、Docker、以后的部署平台都用它确认后端还活着。
    """
    return {"status": "ok"}
