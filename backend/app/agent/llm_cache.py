"""模型回答缓存（12/23，11 号计划：Redis 缓存省成本）：同样的问题不再花钱问第二遍。

只用在 Agent 运行（分类、因子匹配）上，包在客户端外面（和 TracingLLM 一样是装饰器，调用方不用改）：
- 为什么只缓存这两步：它们的问题完全由数据决定（活动名、单位、候选因子），同一份合同重跑、
  “只补缺的”再跑、多份合同里重复出现的活动（评估里 240 / 362 个活动在多个合同里出现）都会问一模一样的问题
- 不缓存问答和报告草稿：问答要看现在的数据；报告的“重写这一节”就是要一份新的稿子，缓存了点重写会拿到同一份

键 = 模型名 + system + user 的 SHA-256（prompt 改了一个字就是新问题，不会拿到旧回答）。只缓存成功、合法的回答：
出错、格式不对的不存，重试时真的再问。过期时间 LLM_CACHE_TTL_HOURS（默认 24 小时，0 = 不缓存）。
"""

import hashlib
import json
import logging
import os
import threading

from app.agent.llm import LLMClient

logger = logging.getLogger(__name__)
DEFAULT_TTL_HOURS = 24


def ttl_seconds() -> int:
    raw = os.getenv("LLM_CACHE_TTL_HOURS", "").strip()
    try:
        hours = float(raw) if raw else DEFAULT_TTL_HOURS
    except ValueError:
        hours = DEFAULT_TTL_HOURS
    return max(0, int(hours * 3600))


class RedisCachingLLM:
    """complete_json 先查 Redis；chat（问答）原样转给里面的客户端。"""

    def __init__(self, inner: LLMClient, client, ttl: int):
        self.inner, self.client, self.ttl = inner, client, ttl
        self.model = inner.model
        self.hits = 0
        self._local = (
            threading.local()
        )  # 匹配的排序步骤在几个线程里同时调用：“这次是不是缓存”按线程分开记

    @property
    def last_usage(self):
        """追踪（TracingLLM）读这次的 token：缓存命中时没花 token → None（记 0），不能拿上一次真调用的数。"""
        return (
            None
            if getattr(self._local, "hit", False)
            else getattr(self.inner, "last_usage", None)
        )

    def __getattr__(
        self, name
    ):  # last_model、last_fallback 等追踪要读的属性：转给里面的客户端
        return getattr(self.inner, name)

    def _key(self, system: str, user: str) -> str:
        digest = hashlib.sha256(f"{self.model}\0{system}\0{user}".encode()).hexdigest()
        return f"cradle:llm:{digest}"

    def complete_json(self, system: str, user: str) -> tuple[dict, int]:
        key = self._key(system, user)
        try:
            cached = self.client.get(key)
        except Exception:  # Redis 连不上：照常问模型，不让缓存挡住正事
            logger.warning("LLM cache unavailable; asking the model", exc_info=True)
            cached = None
        self._local.hit = cached is not None
        if cached is not None:
            self.hits += 1
            return json.loads(cached), 0  # 没花 token
        data, tokens = self.inner.complete_json(system, user)
        try:
            self.client.set(key, json.dumps(data, ensure_ascii=False), ex=self.ttl)
        except Exception:
            logger.warning("Could not store an LLM answer in the cache", exc_info=True)
        return data, tokens

    def chat(self, *args, **kwargs):
        return self.inner.chat(*args, **kwargs)


def cached(llm: LLMClient) -> LLMClient:
    """设了 REDIS_URL、TTL > 0 → 包一层缓存；否则原样返回。"""
    from app.redis_conn import redis_client

    client, ttl = redis_client(), ttl_seconds()
    return RedisCachingLLM(llm, client, ttl) if client is not None and ttl > 0 else llm
