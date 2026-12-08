"""调用 LLM 的薄客户端 + 测试用的假 LLM。

为什么自己写一层，而不用 LangChain 的模型类：我们只需要“发 prompt → 拿回 JSON”这一件事。
openai SDK 一个函数就够了（DeepSeek 和 OpenAI 用同一套接口，改 .env 三行切换），少一层封装更好懂。
节点只依赖下面的 LLMClient 接口，所以测试时换成 FakeLLM，不联网、不花钱、结果固定。
"""

import json
import os
import threading
from collections.abc import Callable
from typing import Protocol

from dotenv import load_dotenv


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
                **({"extra_body": self.extra_body} if self.extra_body else {}),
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


def llm_from_env() -> OpenAICompatibleClient:
    """按 .env 的 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL 创建客户端。

    可选 LLM_EXTRA_BODY：服务商自己的参数（JSON），原样随每个请求发出。
    例：DeepSeek 默认开着思考模式（先输出一段推理再回答，慢、输出 token 多），
    LLM_EXTRA_BODY={"thinking": {"type": "disabled"}} 关掉（12/7 加）。
    """
    load_dotenv()
    missing = [
        k for k in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL") if not os.getenv(k)
    ]
    if missing:
        raise LLMError(f"LLM is not configured: set {', '.join(missing)} in .env.")
    extra = os.getenv("LLM_EXTRA_BODY", "").strip()
    try:
        extra_body = json.loads(extra) if extra else None
    except json.JSONDecodeError as e:
        raise LLMError(f"LLM_EXTRA_BODY in .env is not valid JSON: {e}") from e
    if extra_body is not None and not isinstance(extra_body, dict):
        raise LLMError("LLM_EXTRA_BODY in .env must be a JSON object.")
    return OpenAICompatibleClient(
        os.environ["LLM_BASE_URL"],
        os.environ["LLM_API_KEY"],
        os.environ["LLM_MODEL"],
        extra_body=extra_body,
    )


class FakeLLM:
    """测试用：answer(system, user) 决定回答什么；记下每次收到的 prompt。"""

    model = "fake"

    def __init__(self, answer: Callable[[str, str], dict]):
        self._answer = answer
        self.calls: list[tuple[str, str]] = []

    def complete_json(self, system: str, user: str) -> tuple[dict, int]:
        self.calls.append((system, user))
        return self._answer(system, user), 100
