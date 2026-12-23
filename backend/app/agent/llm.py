"""调用 LLM 的薄客户端 + 测试用的假 LLM。

为什么自己写一层，而不用 LangChain 的模型类：我们只需要“发 prompt → 拿回 JSON”这一件事。
openai SDK 一个函数就够了（DeepSeek 和 OpenAI 用同一套接口，改 .env 三行切换），少一层封装更好懂。
节点只依赖下面的 LLMClient 接口，所以测试时换成 FakeLLM，不联网、不花钱、结果固定。
"""

import json
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Protocol

from dotenv import load_dotenv

# 12/21：某几步临时加的服务商参数（如报告写作关掉 DeepSeek 思考模式），合并到 .env 的 LLM_EXTRA_BODY 上。
# 用 ContextVar：只影响当前线程 / 当前调用里发出的请求，分类、匹配、问答照旧
_OPTIONS: ContextVar[dict | None] = ContextVar("llm_provider_options", default=None)


@contextmanager
def provider_options(extra: dict | None) -> Iterator[None]:
    """with provider_options({...}): 里面发出的请求临时加上这些服务商参数；None = 不加。"""
    token = _OPTIONS.set(extra)
    try:
        yield
    finally:
        _OPTIONS.reset(token)


def _extra_body(own: dict | None) -> dict | None:
    over = _OPTIONS.get()
    return {**(own or {}), **over} if over else own


class LLMError(Exception):
    """LLM 没给出能用的回答（网络 / 账户问题、返回的不是 JSON）。"""


class LLMFormatError(LLMError):
    """请求成功了，但回的不是一个 JSON 对象（真实模型偶尔会这样）。调用方可以让它重说一次。"""

    def __init__(self, message: str, text: str, tokens: int = 0):
        super().__init__(message)
        self.text = text  # 原文（排查用）
        self.tokens = tokens


class LLMClient(Protocol):
    """节点眼里的 LLM：给 system + user 两段文字，返回 (解析好的 JSON, 用了多少 token)。"""

    model: str

    def complete_json(self, system: str, user: str) -> tuple[dict, int]: ...


@dataclass
class ToolCall:
    """模型要调用的一个工具（原生 Function Calling）：arguments 是 JSON 文字，由调用方解析。"""

    id: str
    name: str
    arguments: str


@dataclass
class ChatReply:
    """一次对话请求的结果：要么是文字（content），要么是要调用的工具（tool_calls），也可能两者都有。"""

    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tokens: int = 0
    # 思考模式下模型先写的推理（DeepSeek 的 reasoning_content）：不给用户看，
    # 但同一个问题的后续请求要原样带回去（DeepSeek 的要求），所以存下来
    reasoning: str = ""


# 流式输出时每收到一小段就回调一次：("text", 文字片段) 或 ("tool_args", 工具名, 参数片段)
OnDelta = Callable[..., None]


class ChatClient(Protocol):
    """问答 Agent 眼里的 LLM（12/11 改为原生 Function Calling）：给消息列表和工具清单，
    返回文字或要调用的工具；on_delta 不为空时流式输出，边生成边回调。"""

    model: str

    def chat(
        self, messages: list[dict], tools: list[dict], on_delta: OnDelta | None = None
    ) -> ChatReply: ...


class OpenAICompatibleClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        temperature: float | None = 0,
        extra_body: dict | None = None,
    ):
        from openai import OpenAI  # 用到时才导入：测试不需要它

        # max_retries：429（太频繁）/ 5xx 由 SDK 自动等待后重试
        self._client = OpenAI(base_url=base_url, api_key=api_key, max_retries=3)
        self.model = model
        # temperature=0：尽量让同样的问题得到同样的回答；有的模型（如部分 OpenAI 新模型）不接受这个参数 → None = 不传
        self.temperature = temperature
        # 服务商自己的额外参数（如千问 {"enable_thinking": false} 关掉思考模式）；None = 不传
        self.extra_body = extra_body
        # 最近一次请求的 token 用量（输入 / 输出分开；多模型对比、调用追踪用）。
        # 按线程分开存：匹配的排序步骤在多个线程里同时调用，共用一个变量会读到别的线程的用量
        self._local = threading.local()

    @property
    def last_usage(self):
        """本线程最近一次请求的用量（usage.prompt_tokens / completion_tokens）；还没请求过为 None。"""
        return getattr(self._local, "usage", None)

    def complete_json(self, system: str, user: str) -> tuple[dict, int]:
        self._local.usage = None  # 这次请求失败时，不要读到上一次的用量
        try:
            response = self._client.chat.completions.create(
                model=self.model,
                **(
                    {}
                    if self.temperature is None
                    else {"temperature": self.temperature}
                ),
                **(
                    {"extra_body": extra}
                    if (extra := _extra_body(self.extra_body))
                    else {}
                ),
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            )
        except (
            Exception
        ) as e:  # 网络、key、账户等问题：交给调用方记为“失败”，不算“答错”
            raise LLMError(f"LLM request failed: {e}") from e
        self._local.usage = response.usage
        text = response.choices[0].message.content or ""
        tokens = response.usage.total_tokens if response.usage else 0
        try:
            # strict=False：字符串里有换行等控制字符也能读（模型写长回答时常见）
            data = json.loads(text, strict=False)
        except json.JSONDecodeError as e:
            raise LLMFormatError("LLM did not return valid JSON.", text, tokens) from e
        if not isinstance(data, dict):
            raise LLMFormatError("LLM did not return a JSON object.", text, tokens)
        return data, tokens

    def chat(
        self, messages: list[dict], tools: list[dict], on_delta: OnDelta | None = None
    ) -> ChatReply:
        """原生 Function Calling：tools 用 OpenAI 的 JSON Schema 格式，DeepSeek / OpenAI / 千问都支持。

        on_delta 为空：一次拿回完整回答；不为空：stream=True，边收边回调（问答面板逐字显示）。
        流式时工具调用也是一段段来的（按 index 拼起来），最后一段带用量（include_usage）。
        """
        self._local.usage = None
        kwargs = {
            "model": self.model,
            "messages": messages,
            **({"tools": tools} if tools else {}),
            **({} if self.temperature is None else {"temperature": self.temperature}),
            **(
                {"extra_body": extra} if (extra := _extra_body(self.extra_body)) else {}
            ),
        }
        try:
            if on_delta is None:
                response = self._client.chat.completions.create(**kwargs)
                self._local.usage = response.usage
                msg = response.choices[0].message
                return ChatReply(
                    content=msg.content or "",
                    tool_calls=[
                        ToolCall(c.id, c.function.name, c.function.arguments or "")
                        for c in msg.tool_calls or []
                    ],
                    tokens=response.usage.total_tokens if response.usage else 0,
                    reasoning=getattr(msg, "reasoning_content", None) or "",
                )
            return self._stream(kwargs, on_delta)
        except LLMError:
            raise
        except Exception as e:  # 网络、key、账户问题
            raise LLMError(f"LLM request failed: {e}") from e

    def _stream(self, kwargs: dict, on_delta: OnDelta) -> ChatReply:
        stream = self._client.chat.completions.create(
            **kwargs, stream=True, stream_options={"include_usage": True}
        )
        content, reasoning = [], []
        calls: dict[int, dict] = {}  # index → {"id", "name", "arguments"}
        for chunk in stream:
            if chunk.usage is not None:
                self._local.usage = chunk.usage
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if getattr(delta, "reasoning_content", None):
                reasoning.append(delta.reasoning_content)
            if delta.content:
                content.append(delta.content)
                on_delta("text", delta.content)
            for c in delta.tool_calls or []:
                call = calls.setdefault(
                    c.index, {"id": "", "name": "", "arguments": ""}
                )
                if c.id:
                    call["id"] = c.id
                if c.function and c.function.name:
                    call["name"] += c.function.name
                if c.function and c.function.arguments:
                    call["arguments"] += c.function.arguments
                    on_delta("tool_args", call["name"], c.function.arguments)
        usage = self._local.usage
        return ChatReply(
            content="".join(content),
            tool_calls=[
                ToolCall(c["id"], c["name"], c["arguments"])
                for _, c in sorted(calls.items())
            ],
            tokens=usage.total_tokens if usage else 0,
            reasoning="".join(reasoning),
        )


def _client_from_env(prefix: str) -> OpenAICompatibleClient:
    """按 .env 的 <prefix>BASE_URL / API_KEY / MODEL / EXTRA_BODY 建一个客户端（主模型 LLM_、备用模型 LLM_FALLBACK_）。"""
    missing = [
        prefix + k
        for k in ("BASE_URL", "API_KEY", "MODEL")
        if not os.getenv(prefix + k)
    ]
    if missing:
        raise LLMError(f"LLM is not configured: set {', '.join(missing)} in .env.")
    extra = os.getenv(prefix + "EXTRA_BODY", "").strip()
    try:
        extra_body = json.loads(extra) if extra else None
    except json.JSONDecodeError as e:
        raise LLMError(f"{prefix}EXTRA_BODY in .env is not valid JSON: {e}") from e
    if extra_body is not None and not isinstance(extra_body, dict):
        raise LLMError(f"{prefix}EXTRA_BODY in .env must be a JSON object.")
    return OpenAICompatibleClient(
        os.environ[prefix + "BASE_URL"],
        os.environ[prefix + "API_KEY"],
        os.environ[prefix + "MODEL"],
        extra_body=extra_body,
    )


def llm_from_env(fallback: bool = True):
    """按 .env 的 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL 创建客户端。

    可选 LLM_EXTRA_BODY：服务商自己的参数（JSON），原样随每个请求发出。
    例：DeepSeek 默认开着思考模式（先输出一段推理再回答，慢、输出 token 多），
    LLM_EXTRA_BODY={"thinking": {"type": "disabled"}} 关掉（12/7 加）。

    可选备用模型（12/20，见 app/agent/fallback.py）：设了 LLM_FALLBACK_MODEL，就要同时设
    LLM_FALLBACK_BASE_URL / LLM_FALLBACK_API_KEY（可选 LLM_FALLBACK_EXTRA_BODY、
    LLM_FALLBACK_COOLDOWN 秒，默认 60）；主模型请求失败时自动改问备用模型。
    评估脚本传 fallback=False：评估要测的是一个确定的模型，不能悄悄换成另一个。
    """
    load_dotenv()
    primary = _client_from_env("LLM_")
    if not fallback or not os.getenv("LLM_FALLBACK_MODEL"):
        return primary
    from app.agent.fallback import FallbackLLM  # 避免循环导入（fallback.py 导入本模块）

    backup = _client_from_env("LLM_FALLBACK_")
    cooldown = os.getenv("LLM_FALLBACK_COOLDOWN", "60").strip() or "60"
    try:
        seconds = float(cooldown)
    except ValueError as e:
        raise LLMError(
            "LLM_FALLBACK_COOLDOWN in .env must be a number of seconds."
        ) from e
    if seconds < 0:
        raise LLMError("LLM_FALLBACK_COOLDOWN in .env must not be negative.")
    return FallbackLLM(primary, backup, cooldown=seconds)


class FakeLLM:
    """测试用：answer(system, user) 决定 complete_json 回答什么；记下每次收到的 prompt。

    chat_answer(messages, tools) → ChatReply：问答 Agent 的原生 Function Calling（12/11）。
    流式时把回答分成几小段回调（文字、answer 工具的参数都分段），测试能看到逐段到达。
    """

    model = "fake"

    def __init__(
        self,
        answer: Callable[[str, str], dict] | None = None,
        chat_answer: Callable[[list[dict], list[dict]], ChatReply] | None = None,
    ):
        self._answer = answer
        self._chat_answer = chat_answer
        self.calls: list[tuple[str, str]] = []
        self.chats: list[list[dict]] = []

    def complete_json(self, system: str, user: str) -> tuple[dict, int]:
        if self._answer is None:
            raise LLMError("This fake LLM only answers chat requests.")
        self.calls.append((system, user))
        return self._answer(system, user), 100

    def chat(
        self, messages: list[dict], tools: list[dict], on_delta: OnDelta | None = None
    ) -> ChatReply:
        if self._chat_answer is None:
            raise LLMError("This fake LLM only answers JSON requests.")
        self.chats.append([dict(m) for m in messages])
        reply = self._chat_answer(messages, tools)
        if on_delta is not None:
            for piece in _pieces(reply.content):
                on_delta("text", piece)
            for c in reply.tool_calls:
                for piece in _pieces(c.arguments):
                    on_delta("tool_args", c.name, piece)
        return reply


def _pieces(text: str, size: int = 7) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size)]
