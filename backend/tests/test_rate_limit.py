"""调用模型的接口限流（app/rate_limit.py）：每个用户每小时的上限、超了返回 429 和要等多久。"""

# ruff: noqa: F811

from types import SimpleNamespace

from conftest import TEST_USER
from test_api_runs import client, engine, llm_box  # noqa: F401

from app.auth import current_user
from app.main import app
from app.models import UserRole
from app.rate_limit import WINDOW, Limiter


def test_the_window_slides():
    now = [0.0]
    lim = Limiter(clock=lambda: now[0])
    assert lim.take(("ask", 1), 2) is None
    now[0] = 600
    assert lim.take(("ask", 1), 2) is None
    assert lim.take(("ask", 1), 2) == WINDOW - 600  # 第一次在 600 秒前：还要等 3,000 秒
    assert lim.take(("ask", 2), 2) is None  # 别的用户不受影响
    now[0] = WINDOW  # 第一次调用满一小时
    assert lim.take(("ask", 1), 2) is None
    assert lim.take(("ask", 1), 2) == 600  # 剩下的那次在 600 秒时


def test_asking_too_often_gets_429_with_how_long_to_wait(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ASK_PER_HOUR", "2")
    for _ in range(2):  # 不存在的研究：404，但也算一次（先限流再干活）
        assert (
            client.post(
                "/api/v1/datapoints/999/ask", json={"question": "q"}
            ).status_code
            == 404
        )
    r = client.post(
        "/api/v1/datapoints/999/ask/stream", json={"question": "q"}
    )  # 流式和普通共用一个额度
    assert r.status_code == 429
    assert (
        r.json()["code"] == "rate_limited"
        and "2 questions per hour" in r.json()["message"]
    )
    assert 0 < int(r.headers["Retry-After"]) <= WINDOW


def test_agent_runs_have_their_own_limit(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_AGENT_PER_HOUR", "1")
    monkeypatch.setenv("RATE_LIMIT_ASK_PER_HOUR", "1")
    run = lambda: client.post("/api/v1/datapoints/999/runs", json={"kind": "classify"})
    assert run().status_code == 404
    assert run().status_code == 429
    assert (
        client.post("/api/v1/datapoints/999/ask", json={"question": "q"}).status_code
        == 404
    )


def test_zero_or_a_typo_in_env(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ASK_PER_HOUR", "0")  # 0 = 不限
    for _ in range(5):
        assert (
            client.post(
                "/api/v1/datapoints/999/ask", json={"question": "q"}
            ).status_code
            == 404
        )
    monkeypatch.setenv("RATE_LIMIT_ASK_PER_HOUR", "lots")  # 写错 → 默认 60，接口照常
    assert (
        client.post("/api/v1/datapoints/999/ask", json={"question": "q"}).status_code
        == 404
    )


def test_a_refused_reviewer_does_not_use_up_runs(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_AGENT_PER_HOUR", "1")
    reviewer = SimpleNamespace(
        id=None,
        name="r",
        email="r@example.com",
        role=UserRole.REVIEWER,
        must_change_password=False,
    )
    app.dependency_overrides[current_user] = lambda: reviewer
    for _ in range(3):
        assert (
            client.post(
                "/api/v1/datapoints/999/runs", json={"kind": "classify"}
            ).status_code
            == 403
        )
    app.dependency_overrides[current_user] = lambda: TEST_USER  # 换回研究员
    assert (
        client.post(
            "/api/v1/datapoints/999/runs", json={"kind": "classify"}
        ).status_code
        == 404
    )
