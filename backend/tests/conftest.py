"""所有后端测试共用的设置。

接口都要先登录（NFR-09）。大部分测试测的是业务功能，不是登录本身，所以默认用一个“替身”当前用户
（研究员，名字就叫 researcher，和登录做好之前审计日志里的名字一样）。
测登录 / 权限本身的测试加 @pytest.mark.real_auth，走真正的 cookie 检查（见 test_auth.py）。
"""

import os
from types import SimpleNamespace

import pytest

# 测试用固定的签名密钥，不在 data/ 里生成 session_secret 文件
os.environ.setdefault("SESSION_SECRET", "test-only-secret")
# 12/25 方法知识库只用 BM25：装了向量模型的电脑上，测试也不加载模型、不往默认数据库写向量（向量存储有自己的测试）
os.environ.setdefault("KB_RETRIEVAL", "bm25")

from app.auth import current_user
from app.main import app
from app.models import UserRole
from app.rate_limit import limiter

TEST_USER = SimpleNamespace(
    id=None,
    name="researcher",
    email="researcher@example.com",
    role=UserRole.RESEARCHER,
    must_change_password=False,
)


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "real_auth: use the real sign-in check instead of the test user"
    )


@pytest.fixture(autouse=True)
def signed_in_as_researcher(request):
    if request.node.get_closest_marker("real_auth"):
        yield
        return
    app.dependency_overrides[current_user] = lambda: TEST_USER
    yield
    app.dependency_overrides.pop(current_user, None)


@pytest.fixture(autouse=True)
def fresh_rate_limits():
    """限流计数记在内存里：每个测试从零开始（替身用户都是同一个人）。"""
    limiter.reset()
    yield
    limiter.reset()


@pytest.fixture(autouse=True)
def no_report_fast_drafting(monkeypatch):
    """12/23：本机 .env 里设了 REPORT_LLM_EXTRA_BODY（快写）时，测试结果不能跟着变。
    默认都不开；要测快写的测试自己 setenv。"""
    monkeypatch.delenv("REPORT_LLM_EXTRA_BODY", raising=False)


@pytest.fixture(autouse=True)
def no_redis(monkeypatch):
    """12/23：本机 .env 里设了 REDIS_URL 时，测试也不能连真的 Redis；要用的测试自己换成 fakeredis（use_redis）。"""
    from app.redis_conn import use_redis

    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.delenv("LLM_CACHE_TTL_HOURS", raising=False)
    use_redis(None)
    yield
    use_redis(None)
