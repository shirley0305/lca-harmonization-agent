"""测试模型自动切换（app/agent/fallback.py）：主模型请求失败 → 备用模型；熔断；流式；追踪记录。"""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agent.classify import SYSTEM_PROMPT
from app.agent.fallback import FallbackLLM
from app.agent.llm import (
    ChatReply,
    FakeLLM,
    LLMError,
    LLMFormatError,
    OpenAICompatibleClient,
    llm_from_env,
)
from app.agent.tracing import TracingLLM
from app.db import Base, make_engine
from app.models import CallStatus, LlmCall


class Model:
    """可以设定“这次失败 / 答坏 / 流式发一半再断”的假模型。"""

    def __init__(self, name, fail=False, bad=False, break_after_text=False):
        self.model = name
        self.fail, self.bad, self.break_after_text = fail, bad, break_after_text
        self.calls = 0

    def complete_json(self, system, user):
        self.calls += 1
        if self.fail:
            raise LLMError(f"{self.model} is down")
        if self.bad:
            raise LLMFormatError("not JSON", "oops", 5)
        return {"by": self.model}, 10

    def chat(self, messages, tools, on_delta=None):
        self.calls += 1
        if self.break_after_text and on_delta is not None:
            on_delta("text", "Half an ans")
            raise LLMError("connection dropped")
        if self.fail:
            raise LLMError(f"{self.model} is down")
        if on_delta is not None:
            on_delta("text", f"from {self.model}")
        return ChatReply(content=f"from {self.model}", tokens=7)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_primary_answers_when_it_works():
    p, b = Model("deepseek"), Model("openai")
    llm = FallbackLLM(p, b)
    assert llm.complete_json("s", "u") == ({"by": "deepseek"}, 10)
    assert (p.calls, b.calls) == (1, 0)
    assert llm.last_model == "deepseek" and llm.last_fallback is None
    assert llm.model == "deepseek"  # 对外报主模型


def test_request_failure_switches_to_the_backup():
    p, b = Model("deepseek", fail=True), Model("openai")
    llm = FallbackLLM(p, b)
    assert llm.complete_json("s", "u")[0] == {"by": "openai"}
    assert llm.last_model == "openai"
    assert "deepseek failed: deepseek is down" in llm.last_fallback


def test_bad_format_is_not_a_reason_to_switch():
    # 回答不是 JSON = 模型这次答坏了，调用方会让它重说；不是服务问题
    p, b = Model("deepseek", bad=True), Model("openai")
    llm = FallbackLLM(p, b)
    with pytest.raises(LLMFormatError):
        llm.complete_json("s", "u")
    assert b.calls == 0


def test_both_failing_reports_both_reasons():
    llm = FallbackLLM(Model("deepseek", fail=True), Model("openai", fail=True))
    with pytest.raises(LLMError) as e:
        llm.complete_json("s", "u")
    msg = str(e.value)
    assert "Both models failed" in msg
    assert "deepseek is down" in msg and "openai is down" in msg


def test_circuit_skips_the_primary_during_cooldown_then_retries_it():
    clock = Clock()
    p, b = Model("deepseek", fail=True), Model("openai")
    llm = FallbackLLM(p, b, cooldown=60, clock=clock)
    llm.complete_json("s", "u")
    assert p.calls == 1
    # 冷却期内：不再等主模型失败，直接问备用
    clock.now += 30
    llm.complete_json("s", "u")
    assert (p.calls, b.calls) == (1, 2)
    assert "skipped" in llm.last_fallback
    # 冷却过了、主模型恢复：切回主模型
    clock.now += 31
    p.fail = False
    assert llm.complete_json("s", "u")[0] == {"by": "deepseek"}
    assert llm.last_fallback is None


def test_chat_switches_when_nothing_was_streamed_yet():
    p, b = Model("deepseek", fail=True), Model("openai")
    llm = FallbackLLM(p, b)
    pieces = []
    reply = llm.chat(
        [{"role": "user", "content": "q"}], [], lambda *a: pieces.append(a)
    )
    assert reply.content == "from openai"
    assert pieces == [("text", "from openai")]


def test_chat_does_not_switch_after_part_of_the_answer_was_shown():
    # 用户已经看到一半主模型的回答：再换模型会出现两段不同的回答 → 直接报错
    p, b = Model("deepseek", break_after_text=True), Model("openai")
    llm = FallbackLLM(p, b)
    with pytest.raises(LLMError, match="connection dropped"):
        llm.chat([{"role": "user", "content": "q"}], [], lambda *a: None)
    assert b.calls == 0


def test_chat_without_streaming_switches():
    llm = FallbackLLM(Model("deepseek", fail=True), Model("openai"))
    assert llm.chat([], []).content == "from openai"


def test_tracing_records_which_model_answered(tmp_path):
    eng = make_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng)
    clock = Clock()
    p, b = Model("deepseek", fail=True), Model("openai")
    llm = TracingLLM(FallbackLLM(p, b, clock=clock), factory, datapoint_id=1)
    llm.complete_json(SYSTEM_PROMPT, "u1")
    p.fail = False
    clock.now += 61
    llm.complete_json(SYSTEM_PROMPT, "u2")
    llm.save()
    with factory() as s:
        rows = list(s.scalars(select(LlmCall).order_by(LlmCall.id)))
    assert [(r.model, r.status) for r in rows] == [
        ("openai", CallStatus.OK),
        ("deepseek", CallStatus.OK),
    ]
    assert rows[0].error.startswith("Fallback to openai: deepseek failed")
    assert rows[1].error is None
    eng.dispose()


def test_tracing_does_not_repeat_the_reason_when_both_fail():
    eng = make_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng)
    llm = TracingLLM(
        FallbackLLM(Model("deepseek", fail=True), Model("openai", fail=True)), factory
    )
    with pytest.raises(LLMError):
        llm.complete_json(SYSTEM_PROMPT, "u")
    llm.save()
    with factory() as s:
        row = s.scalars(select(LlmCall)).one()
    assert row.status == CallStatus.ERROR
    assert row.error.startswith("LLM request failed") or row.error.startswith(
        "Both models failed"
    )
    assert row.error.count("deepseek is down") == 1
    eng.dispose()


def test_plain_fake_llm_is_traced_as_before():
    # 没包 FallbackLLM 的客户端：记录和以前一样（模型名 = 它自己）
    eng = make_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng)
    llm = TracingLLM(FakeLLM(lambda s, u: {"ok": 1}), factory)
    llm.complete_json(SYSTEM_PROMPT, "u")
    llm.save()
    with factory() as s:
        row = s.scalars(select(LlmCall)).one()
    assert (row.model, row.error) == ("fake", None)
    eng.dispose()


ENV = ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL", "LLM_EXTRA_BODY",
       "LLM_FALLBACK_BASE_URL", "LLM_FALLBACK_API_KEY", "LLM_FALLBACK_MODEL",
       "LLM_FALLBACK_EXTRA_BODY", "LLM_FALLBACK_COOLDOWN")  # fmt: skip


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(
        "app.agent.llm.load_dotenv", lambda: None
    )  # 不读开发者自己的 .env
    for k in ENV:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("LLM_API_KEY", "sk-a")
    monkeypatch.setenv("LLM_MODEL", "deepseek-flash")
    return monkeypatch


def test_env_without_backup_gives_the_plain_client(env):
    assert isinstance(llm_from_env(), OpenAICompatibleClient)


def test_env_with_backup_gives_a_fallback_client(env):
    env.setenv("LLM_FALLBACK_BASE_URL", "https://api.openai.com/v1")
    env.setenv("LLM_FALLBACK_API_KEY", "sk-b")
    env.setenv("LLM_FALLBACK_MODEL", "gpt-x")
    env.setenv("LLM_FALLBACK_COOLDOWN", "30")
    llm = llm_from_env()
    assert isinstance(llm, FallbackLLM)
    assert (llm.primary.model, llm.backup.model, llm.cooldown) == (
        "deepseek-flash",
        "gpt-x",
        30,
    )
    # 评估脚本要测一个确定的模型：不切换
    assert isinstance(llm_from_env(fallback=False), OpenAICompatibleClient)


def test_env_backup_missing_settings_is_an_error(env):
    env.setenv("LLM_FALLBACK_MODEL", "gpt-x")
    with pytest.raises(LLMError, match="LLM_FALLBACK_BASE_URL, LLM_FALLBACK_API_KEY"):
        llm_from_env()


@pytest.mark.parametrize("value", ["soon", "-5"])
def test_env_bad_cooldown_is_an_error(env, value):
    env.setenv("LLM_FALLBACK_BASE_URL", "https://api.openai.com/v1")
    env.setenv("LLM_FALLBACK_API_KEY", "sk-b")
    env.setenv("LLM_FALLBACK_MODEL", "gpt-x")
    env.setenv("LLM_FALLBACK_COOLDOWN", value)
    with pytest.raises(LLMError, match="COOLDOWN"):
        llm_from_env()
