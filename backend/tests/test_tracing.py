"""测试 LLM 调用追踪（app/agent/tracing.py）：每次调用记一行；失败也记；记录失败不影响业务。"""

import threading
import time

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from test_api_inventory import new_datapoint, upload
from test_api_runs import answer_all, client, engine, llm_box, start  # noqa: F401

from app.agent import tracing
from app.agent.ask import SYSTEM as ASK_PROMPT
from app.agent.classify import SYSTEM_PROMPT
from app.agent.llm import (
    FakeLLM,
    LLMError,
    LLMFormatError,
    OpenAICompatibleClient,
    llm_from_env,
)
from app.agent.match import EXPAND_PROMPT, RANK_PROMPT
from app.agent.tracing import TracingLLM, fingerprint, identify_step, summarize, traced
from app.column_mapping import LLM_SYSTEM
from app.db import Base, make_engine
from app.models import CallStatus, LlmCall


@pytest.fixture
def factory():
    eng = make_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(eng)
    yield sessionmaker(bind=eng)
    eng.dispose()


def calls(factory) -> list[LlmCall]:
    with factory() as s:
        return list(s.scalars(select(LlmCall).order_by(LlmCall.id)))


def test_each_step_is_recognised_by_its_system_prompt():
    assert identify_step(SYSTEM_PROMPT)[0] == "classify"
    assert identify_step(EXPAND_PROMPT)[0] == "expand"
    assert identify_step(RANK_PROMPT)[0] == "rank"
    assert identify_step(LLM_SYSTEM)[0] == "columns"
    assert identify_step("Something else entirely")[0] == "other"


def test_ask_prompt_is_recognised_and_fingerprinted_by_its_template():
    # 问答的 prompt 会填进研究信息：不同研究 → 同一步、同一个指纹
    a = ASK_PROMPT + "\nStudy: A"
    b = ASK_PROMPT + "\nStudy: B"
    assert identify_step(a) == identify_step(b) == ("ask", fingerprint(ASK_PROMPT))


def test_fingerprint_changes_when_the_prompt_changes():
    assert fingerprint("Rank the factors.") == fingerprint("Rank the factors.")
    assert fingerprint("Rank the factors.") != fingerprint("Rank the factors!")
    assert len(fingerprint("x")) == 12


def test_a_successful_call_is_recorded_and_the_answer_passed_through(factory):
    llm = TracingLLM(FakeLLM(lambda s, u: {"ok": True}), factory, 7, 3)
    assert llm.model == "fake"
    assert llm.complete_json(RANK_PROMPT, "activity: diesel") == ({"ok": True}, 100)
    assert calls(factory) == []  # 先攒在内存里
    llm.save()
    [c] = calls(factory)
    assert (c.step, c.status, c.datapoint_id, c.agent_run_id) == ("rank", "ok", 7, 3)
    assert c.model == "fake" and c.prompt_hash == fingerprint(RANK_PROMPT)
    assert c.request == "activity: diesel" and c.response == '{"ok": true}'
    assert c.input_tokens == 100 and c.output_tokens == 0  # 假 LLM 没有分开的用量
    assert c.latency_ms >= 0 and c.error is None


class Failing:
    model = "broken"

    def __init__(self, error: Exception):
        self.error = error

    def complete_json(self, system, user):
        raise self.error


def test_a_failed_request_is_recorded_and_the_error_still_raised(factory):
    llm = TracingLLM(Failing(LLMError("timeout")), factory)
    with pytest.raises(LLMError):
        llm.complete_json(EXPAND_PROMPT, "q")
    llm.save()
    [c] = calls(factory)
    assert c.status == CallStatus.ERROR and c.error == "timeout"
    assert c.response is None and c.step == "expand"


def test_a_bad_format_answer_keeps_the_raw_text(factory):
    error = LLMFormatError("not JSON", "Sure! Here are the factors…", 42)
    llm = TracingLLM(Failing(error), factory)
    with pytest.raises(LLMFormatError):
        llm.complete_json(SYSTEM_PROMPT, "q")
    llm.save()
    [c] = calls(factory)
    assert c.status == CallStatus.BAD_FORMAT
    assert c.response == "Sure! Here are the factors…" and c.input_tokens == 42


def test_recording_failure_never_breaks_the_call(monkeypatch):
    def broken_factory():
        raise RuntimeError("database is down")

    logged = []
    monkeypatch.setattr(tracing.logger, "exception", lambda *a: logged.append(a[0]))
    llm = TracingLLM(FakeLLM(lambda s, u: {"ok": 1}), broken_factory)
    assert llm.complete_json(RANK_PROMPT, "q") == ({"ok": 1}, 100)
    llm.save()  # 写不进去：只打日志，不抛异常
    assert logged == ["Could not record %d LLM calls"]


def test_token_usage_is_kept_per_thread():
    # 匹配的排序步骤在多个线程里同时调用同一个客户端：每个线程只读到自己那次请求的用量
    llm = OpenAICompatibleClient("http://localhost", "key", "m")
    llm._local.usage = "main"
    seen = []
    t = threading.Thread(target=lambda: seen.append(llm.last_usage))
    t.start()
    t.join()
    assert seen == [None] and llm.last_usage == "main"


def test_traced_writes_to_the_same_database_as_the_request(factory):
    with factory() as s:
        llm = traced(FakeLLM(lambda sys, u: {}), s, datapoint_id=1)
    llm.complete_json(SYSTEM_PROMPT, "q")
    llm.save()
    assert [c.step for c in calls(factory)] == ["classify"]


def test_an_agent_run_records_its_llm_calls(client, engine):  # noqa: F811
    dp = new_datapoint(client)
    upload(client, dp)
    run_id = start(client, dp).json()["id"]
    with Session(engine) as s:
        rows = list(s.scalars(select(LlmCall)))
    assert rows and {c.step for c in rows} == {"classify"}
    assert {(c.datapoint_id, c.agent_run_id, c.status) for c in rows} == {
        (dp, run_id, "ok")
    }


def test_summary_per_step_with_failures_and_slowest(factory):
    rows = [
        ("rank", "ok", 100, "a"),
        ("rank", "error", 900, "a"),
        ("rank", "ok", 200, "b"),
        ("expand", "ok", 50, "c"),
    ]
    with factory() as s:
        for step, status, ms, h in rows:
            run = 1 if step == "rank" else 2
            s.add(
                LlmCall(
                    step=step,
                    status=status,
                    latency_ms=ms,
                    prompt_hash=h,
                    model="m",
                    request="q",
                    input_tokens=10,
                    output_tokens=5,
                    agent_run_id=run,
                )
            )
        s.commit()
        summary, slowest = summarize(s)
        rank = next(x for x in summary if x.step == "rank")
        assert (rank.calls, rank.failed, rank.avg_ms, rank.p95_ms) == (3, 1, 400, 900)
        assert (rank.input_tokens, rank.output_tokens, rank.prompts) == (30, 15, 2)
        assert [c.latency_ms for c in slowest] == [900, 200, 100, 50]
        only_run_2, _ = summarize(s, agent_run_id=2)
        assert [x.step for x in only_run_2] == ["expand"]


def test_calls_during_a_run_are_not_blocked_by_its_open_transaction(tmp_path):
    # 12/7 CI 发现：流水线整次运行不提交，SQLite 锁着写入；每次调用马上写会等 5 秒再失败。
    # 现在调用时只攒在内存里，运行结束（事务结束）后再写
    eng = make_engine(f"sqlite:///{tmp_path / 'run.db'}")
    Base.metadata.create_all(eng)
    llm = TracingLLM(FakeLLM(lambda s, u: {}), lambda: Session(eng), agent_run_id=1)
    with Session(eng) as run_session:
        run_session.add(LlmCall(step="x", model="m", status="ok", prompt_hash="h",
                                request="holds the write lock"))  # fmt: skip
        run_session.flush()  # 像流水线一样：写了但没提交
        start = time.perf_counter()
        for _ in range(3):
            llm.complete_json(RANK_PROMPT, "q")
        assert time.perf_counter() - start < 1  # 没有被锁住
        run_session.rollback()
    llm.save()
    with Session(eng) as s:
        assert [c.agent_run_id for c in s.scalars(select(LlmCall))] == [1, 1, 1]
    eng.dispose()


# ---------- 12/7：LLM_EXTRA_BODY（关掉思考模式等服务商参数） ----------


def _llm_env(monkeypatch, extra: str | None):
    monkeypatch.setattr("app.agent.llm.load_dotenv", lambda: None)  # 不读本机的 .env
    for k, v in {
        "LLM_BASE_URL": "http://x",
        "LLM_API_KEY": "k",
        "LLM_MODEL": "m",
    }.items():
        monkeypatch.setenv(k, v)
    if extra is None:
        monkeypatch.delenv("LLM_EXTRA_BODY", raising=False)
    else:
        monkeypatch.setenv("LLM_EXTRA_BODY", extra)


def test_extra_body_comes_from_the_env(monkeypatch):
    _llm_env(monkeypatch, None)
    assert llm_from_env().extra_body is None
    _llm_env(monkeypatch, '{"thinking": {"type": "disabled"}}')
    assert llm_from_env().extra_body == {"thinking": {"type": "disabled"}}


@pytest.mark.parametrize("bad", ["{thinking: off}", '["disabled"]'])
def test_a_bad_extra_body_is_a_clear_configuration_error(monkeypatch, bad):
    _llm_env(monkeypatch, bad)
    with pytest.raises(LLMError, match="LLM_EXTRA_BODY"):
        llm_from_env()


def test_ask_chat_calls_are_recorded_too(factory):
    from app.agent.llm import ChatReply, ToolCall

    reply = ChatReply(tool_calls=[ToolCall("c1", "hotspots", "{}")], tokens=30)
    llm = TracingLLM(FakeLLM(chat_answer=lambda m, t: reply), factory, 7)
    system = ASK_PROMPT + "\nStudy: A"
    got = llm.chat(
        [{"role": "system", "content": system}, {"role": "user", "content": "q"}], []
    )
    assert got is reply
    llm.save()
    [c] = calls(factory)
    assert (c.step, c.status, c.input_tokens) == ("ask", "ok", 30)
    assert '"content": "q"' in c.request and '"hotspots"' in c.response


def test_a_failed_chat_call_is_recorded(factory):
    class Down:
        model = "down"

        def chat(self, messages, tools, on_delta=None):
            raise LLMError("timeout")

    llm = TracingLLM(Down(), factory)
    with pytest.raises(LLMError):
        llm.chat([{"role": "system", "content": ASK_PROMPT}], [])
    llm.save()
    [c] = calls(factory)
    assert (c.step, c.status, c.error) == ("ask", "error", "timeout")
