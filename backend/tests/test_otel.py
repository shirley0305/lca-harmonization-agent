"""标准追踪（app/agent/otel.py，12/18）：LLM 调用和问答的工具调用记成 OpenTelemetry span。

用 OTel SDK 自带的内存导出器接住 span，不连任何外部平台。
"""

# ruff: noqa: F811
# ↑ ctx、engine 等 fixture 来自 test_ask.py，导入后 pytest 按参数名交给下面的测试

import json
import threading

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from test_ask import Raw, ctx, engine  # noqa: F401

from app.agent import otel
from app.agent.ask import ask
from app.agent.classify import SYSTEM_PROMPT
from app.agent.llm import ChatReply, FakeLLM, LLMError, ToolCall
from app.agent.tracing import TracingLLM
from app.db import Base, make_engine


@pytest.fixture
def spans(monkeypatch):
    """换成内存里的 provider；测试结束恢复默认（关）。"""
    monkeypatch.delenv(otel.CAPTURE_ENV, raising=False)
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    otel.use_provider(provider)
    yield exporter
    otel.use_provider(None)


@pytest.fixture
def factory():
    eng = make_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(eng)
    yield sessionmaker(bind=eng)
    eng.dispose()


def by_name(exporter):
    out: dict[str, list] = {}
    for s in exporter.get_finished_spans():
        out.setdefault(s.name, []).append(s)
    return out


def test_off_by_default(monkeypatch):
    for var in (
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
    ):
        monkeypatch.delenv(var, raising=False)
    assert not otel.enabled_by_env()
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
    assert otel.enabled_by_env()
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")  # OTel 的标准总开关
    assert not otel.enabled_by_env()


def test_configure_from_env_installs_an_otlp_exporter(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
    monkeypatch.delenv("OTEL_SDK_DISABLED", raising=False)
    otel.use_provider(None)
    otel._configured = False
    try:
        otel.configure()
        assert otel._provider is not None
        assert otel._provider.resource.attributes["service.name"] == "cradle"
    finally:
        otel.shutdown()
        otel.use_provider(None)


def test_llm_calls_become_child_spans_of_one_run(spans, factory):
    llm = TracingLLM(FakeLLM(lambda s, u: {"ok": True}), factory, 7, 3)
    llm.complete_json(SYSTEM_PROMPT, "first")
    llm.complete_json(SYSTEM_PROMPT, "second")
    # 每次调用一结束就有它的 span；根 span 要等 save() 才结束
    assert set(by_name(spans)) == {"chat fake"}
    llm.save()

    got = by_name(spans)
    (root,) = got["cradle.agent_run"]
    children = got["chat fake"]
    assert len(children) == 2
    for c in children:
        assert c.parent.span_id == root.context.span_id
        assert c.context.trace_id == root.context.trace_id
        assert c.kind == SpanKind.CLIENT
        assert c.attributes["gen_ai.operation.name"] == "chat"
        assert c.attributes["gen_ai.request.model"] == "fake"
        assert c.attributes["cradle.step"] == "classify"
        assert c.attributes["gen_ai.usage.input_tokens"] == 100
        assert c.attributes["cradle.status"] == "ok"
        # 默认不发内容
        assert "gen_ai.input.messages" not in c.attributes
    assert root.attributes["cradle.datapoint_id"] == 7
    assert root.attributes["cradle.agent_run_id"] == 3
    assert root.attributes["cradle.llm_calls"] == 2
    assert root.attributes["gen_ai.usage.input_tokens"] == 200


def test_content_is_sent_only_when_asked(spans, factory, monkeypatch):
    monkeypatch.setenv(otel.CAPTURE_ENV, "true")
    llm = TracingLLM(FakeLLM(lambda s, u: {"answer": 42}), factory)
    llm.complete_json(SYSTEM_PROMPT, "the question")
    llm.save()
    (span,) = by_name(spans)["chat fake"]
    assert span.attributes["gen_ai.input.messages"] == "the question"
    assert json.loads(span.attributes["gen_ai.output.messages"]) == {"answer": 42}


def test_a_failed_call_is_an_error_span_and_still_raises(spans, factory):
    def boom(s, u):
        raise LLMError("service down")

    llm = TracingLLM(FakeLLM(boom), factory)
    with pytest.raises(LLMError):
        llm.complete_json(SYSTEM_PROMPT, "x")
    llm.save()
    (span,) = by_name(spans)["chat fake"]
    assert span.status.status_code == StatusCode.ERROR
    assert span.attributes["cradle.status"] == "error"
    assert any(e.name == "exception" for e in span.events)


def test_calls_from_many_threads_hang_under_the_same_run(spans, factory):
    """匹配的排序步骤在多个线程里同时调用：都要挂在同一个根下（显式传父上下文）。"""
    llm = TracingLLM(FakeLLM(lambda s, u: {}), factory, agent_run_id=1)
    threads = [
        threading.Thread(target=llm.complete_json, args=(SYSTEM_PROMPT, str(i)))
        for i in range(8)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    llm.save()
    got = by_name(spans)
    (root,) = got["cradle.agent_run"]
    assert len(got["chat fake"]) == 8
    assert {c.parent.span_id for c in got["chat fake"]} == {root.context.span_id}


def test_after_save_a_new_trace_starts(spans, factory):
    """脚本会多次 save()：每段各是一棵 trace。"""
    llm = TracingLLM(FakeLLM(lambda s, u: {}), factory)
    llm.complete_json(SYSTEM_PROMPT, "a")
    llm.save()
    llm.complete_json(SYSTEM_PROMPT, "b")
    llm.save()
    roots = by_name(spans)["cradle.llm_session"]
    assert len(roots) == 2
    assert roots[0].context.trace_id != roots[1].context.trace_id


def test_ask_tools_are_spans_between_the_llm_calls(spans, factory, ctx):
    answer = json.dumps({"text": "Done."})
    inner = Raw(
        ChatReply(tool_calls=[ToolCall("c1", "hotspots", "{}")], tokens=30),
        ChatReply(
            tool_calls=[ToolCall("c2", "activity_details", '{"activity_id": 0}')],
            tokens=30,
        ),
        ChatReply(tool_calls=[ToolCall("c3", "answer", answer)], tokens=50),
    )
    inner.model = "script"
    llm = TracingLLM(inner, factory, ctx.dp.id, name="cradle.ask")
    a = ask(ctx.session, ctx.dp, ctx.result, "Where is the hotspot?", llm)
    llm.save()
    assert a.answer == "Done."

    got = by_name(spans)
    (root,) = got["cradle.ask"]
    assert len(got["chat script"]) == 3
    hot = got["execute_tool hotspots"][0]
    bad = got["execute_tool activity_details"][0]
    for s in (hot, bad, *got["chat script"]):
        assert s.parent.span_id == root.context.span_id
    assert hot.attributes["gen_ai.tool.name"] == "hotspots"
    assert hot.status.status_code != StatusCode.ERROR
    assert bad.status.status_code == StatusCode.ERROR  # 工具报错（没有 activity 0）
    assert got["chat script"][0].attributes["gen_ai.response.tool_calls"] == (
        "hotspots",
    )
    # 先后顺序：LLM → 工具 → LLM → 工具 → LLM
    order = sorted([*got["chat script"], hot, bad], key=lambda s: s.start_time)
    assert [s.name.split()[0] for s in order] == [
        "chat",
        "execute_tool",
        "chat",
        "execute_tool",
        "chat",
    ]


def test_without_otel_ask_still_works_with_a_plain_client(ctx):
    """没有 TracingLLM（测试的假客户端）时，工具 span 是空操作。"""
    answer = json.dumps({"text": "Fine."})
    llm = Raw(
        ChatReply(tool_calls=[ToolCall("c1", "overview", "{}")], tokens=30),
        ChatReply(tool_calls=[ToolCall("c2", "answer", answer)], tokens=50),
    )
    assert ask(ctx.session, ctx.dp, ctx.result, "q", llm).answer == "Fine."
