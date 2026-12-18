"""标准追踪（12/18）：把 LLM 调用和问答的工具调用记成 OpenTelemetry span，发给任何支持 OTLP 的追踪平台。

为什么已经有 llm_call 表（tracing.py）还要这个：
- llm_call 表是“自己建的记录”：适合本系统里汇总（scripts/llm_trace_report.py）和回归检查
- OpenTelemetry（OTel）是业界标准：同一份数据可以发给 Jaeger、Langfuse、Grafana Tempo、Arize Phoenix 等，
  换平台只改环境变量、不改代码；还能看到“一次运行 / 一次问答”里每一步的先后和耗时（瀑布图）
  类比：llm_call 是自己记的流水账；OTel 是按国际格式开的发票，哪个财务系统都能读

核心概念：
- span = 一段有开始和结束的工作（一次 LLM 调用、一次工具调用），带属性（模型、token…）
- trace = 一棵 span 树：根是“一次 Agent 运行 / 一次问答”，下面挂每次 LLM 调用和工具调用
- OTLP = 发送 span 的标准协议；exporter = 负责发的部件（这里用 HTTP）
- 属性名按 OTel 的 GenAI 语义约定（gen_ai.*），追踪平台认得出这是 LLM 调用、能算 token

三条原则（和 tracing.py 一样）：
1. 默认关：没设 OTEL_EXPORTER_OTLP_ENDPOINT（或 ..._TRACES_ENDPOINT）就用 OTel 自带的“空追踪器”，几乎没有开销
2. 默认不发内容：只发步骤名、模型、token、耗时、状态；prompt 和回答原文要设
   OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=true 才发（OTel 的标准开关）——
   内容可能有 ecoinvent 因子名（只能本地用），发到外部平台前要想清楚
3. 追踪失败绝不影响业务：发送在后台批量进行（BatchSpanProcessor），发不出去只丢 span
"""

from __future__ import annotations

import atexit
import logging
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.trace import Span, SpanKind, Status, StatusCode, Tracer

logger = logging.getLogger(__name__)

TRACER_NAME = "cradle"
CAPTURE_ENV = "OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT"
_lock = threading.Lock()
_provider: Any = None  # 我们自己装的 TracerProvider；None = 还没装（或没开）
_configured = False


def enabled_by_env() -> bool:
    if os.getenv("OTEL_SDK_DISABLED", "").lower() == "true":
        return False
    return bool(
        os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
        or os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
    )


def capture_content() -> bool:
    return os.getenv(CAPTURE_ENV, "").lower() == "true"


def configure() -> None:
    """按环境变量装一次 OTLP 导出（地址、请求头等由 exporter 自己读标准的 OTEL_* 变量）。可以重复调用。"""
    global _provider, _configured
    with _lock:
        if _configured:
            return
        _configured = True
        if not enabled_by_env():
            return
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                OTLPSpanExporter,
            )
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor

            provider = TracerProvider(
                resource=Resource.create(
                    {"service.name": os.getenv("OTEL_SERVICE_NAME", "cradle")}
                )
            )
            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
            _provider = provider
            atexit.register(shutdown)  # 脚本结束时把剩下的 span 发完
            logger.info("OpenTelemetry tracing on: spans go to the OTLP endpoint")
        except Exception:  # 配错了也不能让系统起不来
            logger.exception(
                "Could not start OpenTelemetry tracing; continuing without it"
            )


def use_provider(provider: Any) -> None:
    """测试用：换成内存里的 provider（None = 恢复默认）。"""
    global _provider, _configured
    with _lock:
        _provider, _configured = provider, provider is not None


def tracer() -> Tracer:
    configure()
    if _provider is not None:
        return _provider.get_tracer(TRACER_NAME)
    return trace.get_tracer(TRACER_NAME)  # 没装 provider → OTel 的空追踪器


def shutdown() -> None:
    """进程退出前把还没发出去的 span 发完（脚本结束、服务器关闭时）。"""
    if _provider is not None:
        try:
            _provider.shutdown()
        except Exception:
            logger.exception("OpenTelemetry shutdown failed")


def start_root(name: str, attributes: dict[str, Any]) -> tuple[Span, Context]:
    """一次 Agent 运行 / 一次问答的根 span；返回 (span, 以它为父的上下文)。

    为什么显式传上下文、不用“当前 span”：匹配的排序步骤在多个线程里同时调用 LLM，
    线程之间不会自动继承“当前 span”；把父上下文存起来、每次显式传，所有调用都挂在同一棵树上。
    """
    span = tracer().start_span(
        name, attributes={k: v for k, v in attributes.items() if v is not None}
    )
    return span, trace.set_span_in_context(span)


@contextmanager
def llm_span(parent: Context | None, model: str, step: str) -> Iterator[Span]:
    """一次 LLM 调用（GenAI 约定：span 名 “chat <模型>”，kind = CLIENT）。"""
    with tracer().start_as_current_span(
        f"chat {model}",
        context=parent,
        kind=SpanKind.CLIENT,
        attributes={
            "gen_ai.operation.name": "chat",
            "gen_ai.request.model": model,
            "cradle.step": step,
        },
        record_exception=True,
        set_status_on_exception=True,
    ) as span:
        yield span


@contextmanager
def tool_span(llm: Any, name: str) -> Iterator[Span]:
    """问答 Agent 执行一个工具（GenAI 约定：“execute_tool <工具名>”），挂在这次问答的根 span 下。

    llm 是 TracingLLM 时用它的根上下文；其他客户端（测试的假 LLM）没有 → 空操作也照常运行。
    """
    parent = getattr(llm, "otel_context", None)
    parent = parent() if callable(parent) else None
    with tracer().start_as_current_span(
        f"execute_tool {name}",
        context=parent,
        kind=SpanKind.INTERNAL,
        attributes={"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": name},
        record_exception=True,
        set_status_on_exception=True,
    ) as span:
        yield span


def mark_error(span: Span, message: str) -> None:
    span.set_status(Status(StatusCode.ERROR, message[:500]))
