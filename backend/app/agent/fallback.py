"""模型自动切换（12/20）：主模型请求失败 → 同一个请求改问备用模型。

为什么要：系统只接一家模型服务时，它一出问题（宕机、限流、账户欠费、网络）整个 Agent 就停了。
线上服务的常见做法是“兜底模型”（fallback / backup model）：主模型失败，自动换另一家再问一次。

做法 = 装饰器（同 TracingLLM）：FallbackLLM 和真正的客户端长得一样（complete_json / chat），
包在主、备两个客户端外面；调用方一行都不用改。

    调用方 → TracingLLM → FallbackLLM ─┬→ 主模型（DeepSeek）
                                        └→ 备用模型（如 OpenAI），主模型失败时

规则：
1. 只有“请求失败”（LLMError：网络、key、账户、服务宕机，SDK 已自动重试 3 次之后）才换；
   “回答不是 JSON”（LLMFormatError）是模型这一次答坏了，不是服务问题 → 照常交给调用方（调用方会让它重说）。
2. 熔断（circuit breaker）：主模型失败后，接下来 cooldown 秒内直接问备用模型。
   否则每个请求都要先等主模型重试失败（几秒到几十秒），一次匹配几百个请求会慢得不能用。
   冷却过了再试主模型，恢复了就切回来。
3. 流式问答已经把主模型的一部分文字发给用户时不能再换（换了会出现两段不同的回答）→ 直接报错。
   还没发出任何文字（最常见：连不上）就换。
4. 两个都失败 → 报一个错误，写清两边的原因。
5. 每次实际回答的是哪个模型、有没有切换，记在本线程（last_model / last_fallback），
   TracingLLM 读它记进 llm_call 表和 OpenTelemetry span，所以事后能查哪些请求是备用模型答的。
"""

import logging
import threading
import time
from collections.abc import Callable

from app.agent.llm import (
    ChatReply,
    LLMError,
    LLMFormatError,
    OnDelta,
    provider_options,
)

logger = logging.getLogger(__name__)


class FallbackLLM:
    def __init__(
        self,
        primary,
        backup,
        cooldown: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.primary = primary
        self.backup = backup
        # 对外报主模型的名字（记进 agent_run.model）；每次实际用的是哪个看 last_model
        self.model = primary.model
        self.cooldown = cooldown
        self._clock = clock
        self._lock = threading.Lock()
        self._skip_primary_until = 0.0  # 熔断：在这个时间点之前直接用备用模型
        self._local = threading.local()

    # ---- 给 TracingLLM / 评估脚本读的“上一次”信息（按线程分开：排序步骤多线程同时调用）----
    @property
    def last_model(self) -> str | None:
        return getattr(self._local, "model", None)

    @property
    def last_fallback(self) -> str | None:
        """上一次切换到备用模型的原因（主模型的错误或“熔断中”）；没切换为 None。"""
        return getattr(self._local, "fallback", None)

    @property
    def last_usage(self):
        client = getattr(self._local, "client", None)
        return getattr(client, "last_usage", None) if client is not None else None

    # ---- 熔断 ----
    def _primary_open(self) -> bool:
        with self._lock:
            return self._clock() >= self._skip_primary_until

    def _trip(self) -> None:
        with self._lock:
            self._skip_primary_until = self._clock() + self.cooldown

    def _reset(self) -> None:
        with self._lock:
            self._skip_primary_until = 0.0

    def _served(self, client, fallback: str | None) -> None:
        self._local.client = client
        self._local.model = client.model
        self._local.fallback = fallback

    # ---- 两种请求共用的流程 ----
    def _call(self, ask, can_switch: Callable[[], bool] = lambda: True):
        self._local.client = self._local.model = self._local.fallback = None
        if self._primary_open():
            try:
                result = ask(self.primary)
            except LLMFormatError:
                self._served(self.primary, None)
                raise
            except LLMError as e:
                if not can_switch():
                    self._served(self.primary, None)
                    raise
                self._trip()
                reason = f"{self.primary.model} failed: {e}"
                logger.warning("LLM fallback: %s; asking %s", reason, self.backup.model)
            else:
                self._served(self.primary, None)
                return result
        else:
            reason = (
                f"{self.primary.model} skipped (failed in the last {self.cooldown:g}s)"
            )
        try:
            # 临时参数是给主模型服务商的（如 DeepSeek 的 thinking），备用模型不认识，去掉
            with provider_options(None):
                result = ask(self.backup)
        except LLMFormatError:
            self._served(self.backup, reason)
            raise
        except LLMError as e:
            self._served(self.backup, reason)
            raise LLMError(
                f"Both models failed. {reason}; backup {self.backup.model} failed: {e}"
            ) from e
        self._served(self.backup, reason)
        return result

    def complete_json(self, system: str, user: str) -> tuple[dict, int]:
        return self._call(lambda c: c.complete_json(system, user))

    def chat(
        self, messages: list[dict], tools: list[dict], on_delta: OnDelta | None = None
    ) -> ChatReply:
        if on_delta is None:
            return self._call(lambda c: c.chat(messages, tools))
        sent = [False]  # 主模型是否已经发出过文字

        def tracked(kind, *args):
            sent[0] = True
            on_delta(kind, *args)

        def ask(client):
            return client.chat(
                messages, tools, tracked if client is self.primary else on_delta
            )

        return self._call(ask, can_switch=lambda: not sent[0])

    def close_circuit(self) -> None:
        """测试 / 运维用：立刻恢复先试主模型。"""
        self._reset()
