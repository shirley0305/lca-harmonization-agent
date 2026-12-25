"""LLM 调用追踪（12/7）：每调用一次 LLM，在 llm_call 表里记一行（哪一步、模型、token、耗时、问了什么、答了什么）。

做法 = 装饰器（Decorator）：TracingLLM 和真正的客户端长得一样（都有 complete_json），包在它外面。
调用方完全不知道自己被记录了：5 处调用 LLM 的代码一行都不用改（同 compare_models.py 里的 MeteredLLM、CachingLLM）。

    调用方 → TracingLLM（掐表、记一行）→ OpenAICompatibleClient → 模型服务

三个原则：
1. 先攒在内存里，最后一次写（save）：运行结束后（成功或失败都写）、问答回答完以后。
   为什么不每次调用马上写：流水线整次运行不提交，SQLite 在这期间锁着写入；另开会话马上写会被锁住，
   每次等 5 秒再失败（12/7 CI 的浏览器测试因此超时）。PostgreSQL 没有这个问题，但本机和测试用 SQLite。
2. 记录用自己的数据库会话、自己提交：流水线出错回滚时，记录还在（出错时最需要看记录）。
3. 记录失败绝不影响业务：写不进数据库只打一行日志，回答照常返回。

12/18：同一个装饰器顺便发 OpenTelemetry span（app/agent/otel.py，默认关）：
一个 TracingLLM = 一次 Agent 运行或一次问答 = 一棵 trace；每次 LLM 调用是它下面的一个 span。
"""

import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent import otel
from app.agent.ask import SYSTEM as ASK_PROMPT
from app.agent.classify import SYSTEM_PROMPT as CLASSIFY_PROMPT
from app.agent.conversation import SUMMARY_PROMPT
from app.agent.llm import ChatReply, LLMClient, LLMError, LLMFormatError, OnDelta
from app.agent.match import EXPAND_PROMPT, RANK_PROMPT, REVIEW_PROMPT
from app.agent.report import EDIT_PROMPT as REPORT_EDIT_PROMPT
from app.agent.report import PLAN_PROMPT as REPORT_PLAN_PROMPT
from app.agent.report import WRITE_PROMPT as REPORT_WRITE_PROMPT
from app.column_mapping import LLM_SYSTEM as COLUMNS_PROMPT
from app.models import CallStatus, LlmCall

logger = logging.getLogger(__name__)

# 哪一步：按 system prompt 认出来（每一步的 system prompt 都是代码里的一个常量）。
# 为什么不让调用方传“步骤名”：那样 5 处调用都要改，LLMClient 接口也要改；
# 匹配的排序步骤还在多个线程里同时调用，按 prompt 认最简单、也不会认错。
# 问答的 prompt 会填进研究信息（.format），所以按开头一段比，指纹也按模板算。
STEPS = {
    "classify": CLASSIFY_PROMPT,
    "expand": EXPAND_PROMPT,
    "rank": RANK_PROMPT,
    "review": REVIEW_PROMPT,
    "ask": ASK_PROMPT,
    "columns": COLUMNS_PROMPT,
    "report_plan": REPORT_PLAN_PROMPT,  # 12/21 报告草稿：planner
    "report_write": REPORT_WRITE_PROMPT,  # 12/21 报告草稿：writer（每节一次，checker 退回时再一次）
    "report_edit": REPORT_EDIT_PROMPT,
    "ask_summary": SUMMARY_PROMPT,  # 12/25 长对话：更早几轮的摘要  # 12/21 报告草稿：editor（摘要 + 全文提示）
}
PREFIX = 80  # 比较开头多少个字


def fingerprint(text: str) -> str:
    """prompt 的指纹：内容一样 → 指纹一样；改了一个字 → 指纹就变。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def identify_step(system: str) -> tuple[str, str]:
    """(步骤名, prompt 指纹)。认不出的 prompt 记为 other，指纹按原文算。"""
    for step, template in STEPS.items():
        if system[:PREFIX] == template[:PREFIX]:
            return step, fingerprint(template)
    return "other", fingerprint(system)


def _served_by(inner: LLMClient, default: str) -> tuple[str, str | None]:
    """(实际回答的模型, 切换原因)。包了 FallbackLLM 时可能是备用模型；普通客户端就是它自己。"""
    return (
        getattr(inner, "last_model", None) or default,
        getattr(inner, "last_fallback", None),
    )


def _usage(inner: LLMClient, total: int) -> tuple[int, int]:
    """输入 / 输出 token。真客户端有 last_usage；假 LLM 没有 → 总数都算输入。"""
    usage = getattr(inner, "last_usage", None)
    if usage is None:
        return total, 0
    return usage.prompt_tokens or 0, usage.completion_tokens or 0


class TracingLLM:
    """包在任何 LLMClient 外面；datapoint_id、agent_run_id 说明这些调用属于哪份研究、哪次运行。"""

    def __init__(
        self,
        inner: LLMClient,
        session_factory: Callable[[], Session],
        datapoint_id: int | None = None,
        agent_run_id: int | None = None,
        name: str | None = None,
    ):
        self.inner = inner
        self.model = inner.model  # 调用方会读 llm.model（记进 agent_run）
        self._session_factory = session_factory
        self._datapoint_id = datapoint_id
        self._agent_run_id = agent_run_id
        self._pending: list[dict] = []  # 还没写进数据库的记录
        self._lock = threading.Lock()
        # OTel 根 span 的名字：“cradle.agent_run” / “cradle.ask” / 脚本里的 “cradle.llm_session”
        self._name = name or (
            "cradle.agent_run" if agent_run_id else "cradle.llm_session"
        )
        self._root = None  # 第一次调用时才开；save() 时结束
        self._root_ctx = None
        self._root_calls = 0
        self._root_tokens = [0, 0]

    def otel_context(self):
        """这棵 trace 的父上下文（问答的工具 span 也挂在这里）。"""
        with self._lock:
            if self._root is None:
                self._root, self._root_ctx = otel.start_root(
                    self._name,
                    {
                        "cradle.datapoint_id": self._datapoint_id,
                        "cradle.agent_run_id": self._agent_run_id,
                        "gen_ai.request.model": self.model,
                    },
                )
            return self._root_ctx

    def _span(self, step: str):
        root_ctx = self.otel_context()
        # 12/23：在一个步骤 span 里调用（报告的“写一节”）→ 挂在那一步下面；否则挂在根上
        return otel.llm_span(otel.parent_for(self._root, root_ctx), self.model, step)

    def _annotate(self, span, status, tokens: int, request: str, response: str | None):
        """给 LLM span 加上结果：token、状态；开了内容采集才放原文。"""
        input_tokens, output_tokens = _usage(self.inner, tokens)
        model, fallback = _served_by(self.inner, self.model)
        span.set_attribute("gen_ai.response.model", model)
        if fallback:
            span.set_attribute("cradle.fallback", fallback)
        span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
        span.set_attribute("gen_ai.usage.output_tokens", output_tokens)
        span.set_attribute("cradle.status", status.value)
        if otel.capture_content():
            span.set_attribute("gen_ai.input.messages", request)
            if response is not None:
                span.set_attribute("gen_ai.output.messages", response)
        with self._lock:
            self._root_calls += 1
            self._root_tokens[0] += input_tokens
            self._root_tokens[1] += output_tokens

    def complete_json(self, system: str, user: str) -> tuple[dict, int]:
        step, prompt_hash = identify_step(system)
        start = time.perf_counter()
        with self._span(step) as span:
            span.set_attribute("cradle.prompt_hash", prompt_hash)
            try:
                data, tokens = self.inner.complete_json(system, user)
            except LLMFormatError as e:
                self._annotate(span, CallStatus.BAD_FORMAT, e.tokens, user, e.text)
                self._record(step, prompt_hash, user, start, CallStatus.BAD_FORMAT,
                             e.text, str(e), e.tokens)  # fmt: skip
                raise
            except LLMError as e:
                self._annotate(span, CallStatus.ERROR, 0, user, None)
                self._record(step, prompt_hash, user, start, CallStatus.ERROR,
                             None, str(e), 0)  # fmt: skip
                raise
            response = json.dumps(data, ensure_ascii=False)
            self._annotate(span, CallStatus.OK, tokens, user, response)
            self._record(step, prompt_hash, user, start, CallStatus.OK,
                         response, None, tokens)  # fmt: skip
        return data, tokens

    def chat(
        self, messages: list[dict], tools: list[dict], on_delta: OnDelta | None = None
    ) -> ChatReply:
        """问答 Agent 的原生 Function Calling（12/11）：同样掐表、记一行；请求记最后一条消息（新问题或工具结果）。"""
        system = messages[0]["content"] if messages else ""
        step, prompt_hash = identify_step(system)
        request = json.dumps(messages[-1], ensure_ascii=False)
        start = time.perf_counter()
        with self._span(step) as span:
            span.set_attribute("cradle.prompt_hash", prompt_hash)
            try:
                reply = self.inner.chat(messages, tools, on_delta)
            except LLMError as e:
                self._annotate(span, CallStatus.ERROR, 0, request, None)
                self._record(step, prompt_hash, request, start, CallStatus.ERROR,
                             None, str(e), 0)  # fmt: skip
                raise
            response = json.dumps(
                {
                    "content": reply.content,
                    "tool_calls": [
                        {"name": c.name, "arguments": c.arguments}
                        for c in reply.tool_calls
                    ],
                },
                ensure_ascii=False,
            )
            span.set_attribute(
                "gen_ai.response.tool_calls", [c.name for c in reply.tool_calls]
            )
            self._annotate(span, CallStatus.OK, reply.tokens, request, response)
            self._record(step, prompt_hash, request, start, CallStatus.OK,
                         response, None, reply.tokens)  # fmt: skip
        return reply

    def _record(
        self,
        step: str,
        prompt_hash: str,
        request: str,
        start: float,
        status: CallStatus,
        response: str | None,
        error: str | None,
        tokens: int,
    ) -> None:
        input_tokens, output_tokens = _usage(self.inner, tokens)
        model, fallback = _served_by(self.inner, self.model)
        # 备用模型答的：成功时 error 一栏写切换原因，答坏了写在原错误前面（两边都失败时原错误里已写明）
        if fallback and not (error or "").startswith("Both models failed"):
            note = f"Fallback to {model}: {fallback}"
            error = note if error is None else f"{note}. {error}"
        row = {
            "step": step,
            "datapoint_id": self._datapoint_id,
            "agent_run_id": self._agent_run_id,
            "model": model,
            "status": status,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "latency_ms": round((time.perf_counter() - start) * 1000),
            "prompt_hash": prompt_hash,
            "request": request,
            "response": response,
            "error": error[:2000] if error else None,
            "created_at": datetime.now(UTC),
        }
        with self._lock:  # 排序步骤在多个线程里同时调用
            self._pending.append(row)

    def save(self) -> None:
        """把攒下的记录一次写进数据库（自己的会话、自己提交）。写失败只打日志，绝不影响业务。
        同时结束这棵 OTel trace 的根 span（写上调用次数和 token 合计）；之后再调用会开一棵新的。"""
        with self._lock:
            root, self._root, self._root_ctx = self._root, None, None
            calls, (tin, tout) = self._root_calls, self._root_tokens
            self._root_calls, self._root_tokens = 0, [0, 0]
        if root is not None:
            root.set_attribute("cradle.llm_calls", calls)
            root.set_attribute("gen_ai.usage.input_tokens", tin)
            root.set_attribute("gen_ai.usage.output_tokens", tout)
            root.end()
        with self._lock:
            rows, self._pending = self._pending, []
        if not rows:
            return
        try:
            with self._session_factory() as session:
                session.add_all(LlmCall(**row) for row in rows)
                session.commit()
        except Exception:
            logger.exception("Could not record %d LLM calls", len(rows))


def traced(
    llm: LLMClient,
    session: Session,
    datapoint_id: int | None = None,
    agent_run_id: int | None = None,
    name: str | None = None,
) -> TracingLLM:
    """接口里用：记录写进和这个请求同一个数据库，但用自己的会话（自己提交，不跟请求一起回滚）。

    用请求会话的连接（bind）开新会话，而不是全局的 SessionLocal：测试里请求用的是内存数据库，
    记录也就写进内存数据库，绝不会写到真的 data/app.db。
    """
    engine = session.get_bind()
    return TracingLLM(llm, lambda: Session(engine), datapoint_id, agent_run_id, name)


# ---------- 看记录：按步骤汇总（scripts/llm_trace_report.py 打印成表） ----------


@dataclass
class StepSummary:
    step: str
    calls: int
    failed: int  # error + bad_format
    avg_ms: int
    p95_ms: int  # 95% 的调用不超过这个时间（比平均更能看出“偶尔很慢”）
    input_tokens: int
    output_tokens: int
    prompts: int  # 用过几个不同的 prompt（指纹）：大于 1 = 这段时间里 prompt 改过


def _p95(values: list[int]) -> int:
    ordered = sorted(values)
    return ordered[max(0, -(-len(ordered) * 95 // 100) - 1)]


def summarize(
    session: Session,
    datapoint_id: int | None = None,
    agent_run_id: int | None = None,
    since: datetime | None = None,
) -> tuple[list[StepSummary], list[LlmCall]]:
    """(每一步的汇总, 最慢的 5 次调用)。可以只看某份研究、某次运行、某个时间以后。"""
    query = select(LlmCall)
    if datapoint_id is not None:
        query = query.where(LlmCall.datapoint_id == datapoint_id)
    if agent_run_id is not None:
        query = query.where(LlmCall.agent_run_id == agent_run_id)
    if since is not None:
        query = query.where(LlmCall.created_at >= since)
    rows = list(session.scalars(query))
    by_step: dict[str, list[LlmCall]] = {}
    for c in rows:
        by_step.setdefault(c.step, []).append(c)
    summary = [
        StepSummary(
            step=step,
            calls=len(cs),
            failed=sum(c.status != CallStatus.OK for c in cs),
            avg_ms=round(sum(c.latency_ms for c in cs) / len(cs)),
            p95_ms=_p95([c.latency_ms for c in cs]),
            input_tokens=sum(c.input_tokens for c in cs),
            output_tokens=sum(c.output_tokens for c in cs),
            prompts=len({c.prompt_hash for c in cs}),
        )
        for step, cs in sorted(by_step.items())
    ]
    slowest = sorted(rows, key=lambda c: c.latency_ms, reverse=True)[:5]
    return summary, slowest
