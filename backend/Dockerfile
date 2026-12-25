# 后端镜像：Python 3.12 + uv，按 uv.lock 装运行依赖（不装 pytest、ruff 等开发依赖）
# 构建上下文是项目根目录（见 docker-compose.yml），所以下面的路径都相对于根目录
FROM python:3.12-slim

# 同前端：构建时装上 Debian 已发布的安全修复，再删掉包索引（镜像不变大）
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/*

# uv：从官方镜像里复制一个固定版本的 uv 可执行文件
COPY --from=ghcr.io/astral-sh/uv:0.12.19 /uv /usr/local/bin/uv

# 用镜像自带的 Python 3.12，不再另外下载（pyproject.toml 里的 only-managed 是给本机开发用的）
ENV UV_PYTHON_PREFERENCE=only-system \
    UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

WORKDIR /app

# 先只复制依赖清单再安装：依赖没变时，这一层直接用缓存，重新构建只要几秒
COPY pyproject.toml uv.lock .python-version ./
# 12/25 UV_EXTRAS：可选依赖。生产配置传 "--extra rag"（向量模型）；开发配置和 CI 不装，镜像小、构建快
ARG UV_EXTRAS=""
RUN uv sync --locked --no-dev --no-install-project --python-preference only-system ${UV_EXTRAS}

# 再复制代码（代码常改，放在后面）
COPY alembic.ini ./
COPY backend ./backend
# 12/14 方法说明：问答的 methodology 工具查它（backend/app/agent/knowledge.py）
COPY docs/methodology ./docs/methodology
# 12/20 AI evaluation 页：评估脚本写的汇总结果（只有数字），GET /api/v1/ai-evaluation 读它
COPY docs/evaluation ./docs/evaluation
COPY scripts/import_factors.py ./scripts/import_factors.py

# 让 alembic、uvicorn 等命令直接用 .venv 里的版本
ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 8000

# 启动时：先把数据库升级到最新结构，再启动后端（0.0.0.0 = 接受容器外部的连接）
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000 --app-dir backend"]
