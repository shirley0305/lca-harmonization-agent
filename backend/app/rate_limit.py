"""给会调用大模型的接口限流（12/16）：每个用户每小时最多问几次、跑几次 Agent。

为什么要：问答和 Agent 运行每次都花 LLM 的钱（key 是自己的）。部署到网上时，一个账号反复点就能把额度用光
（不管是故意的还是脚本出错）。登录接口已有“输错 5 次锁 15 分钟”，这里补上调用模型的接口。

做法：滑动窗口——记下每个用户最近一小时里每次调用的时间，满了就拒绝（429 + Retry-After），
说明还要等多久。上限在 .env 里调，设 0 = 不限：
  RATE_LIMIT_ASK_PER_HOUR=60     问答（/ask、/ask/stream），每个问题算一次
  RATE_LIMIT_AGENT_PER_HOUR=20   启动分类 / 因子匹配（一次运行会对很多条活动调用模型）
记在哪：默认在内存里（单进程够用，重启后清零）；12/23 起设了 REDIS_URL 就记在 Redis 里——
后端开几个进程、几台机器都数同一份，重启也不清零（RedisLimiter：每个用户一个有序集合，分数 = 调用时间）。
猜表头（/files/columns）不限：规则认不出的列才问模型，只发列标题，很便宜。
"""

import logging
import math
import os
import threading
import time
import uuid
from collections import deque

from fastapi import Depends
from redis.exceptions import RedisError

from app.auth import CurrentUser
from app.redis_conn import redis_client

logger = logging.getLogger(__name__)
WINDOW = 3600.0  # 一小时（秒）

# 桶 → （.env 变量，默认上限，提示里怎么称呼）
LIMITS = {
    "ask": ("RATE_LIMIT_ASK_PER_HOUR", 60, "questions"),
    "agent": ("RATE_LIMIT_AGENT_PER_HOUR", 20, "agent runs"),
}


class RateLimited(Exception):
    """超出上限：由 main.py 转成 429 {code, message}，带 Retry-After。"""

    def __init__(self, message: str, retry_after: int):
        super().__init__(message)
        self.message, self.retry_after = message, retry_after


class Limiter:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._hits: dict[tuple, deque[float]] = {}
        self._lock = threading.Lock()  # 问答流式在线程里跑，请求也可能同时到

    def take(self, key: tuple, limit: int) -> float | None:
        """记一次调用；没超 → None，超了 → 还要等几秒（这次不记）。"""
        now = self.clock()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] >= WINDOW:
                hits.popleft()
            if len(hits) >= limit:
                return WINDOW - (now - hits[0])
            hits.append(now)
            return None

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = Limiter()


class RedisLimiter:
    """同一个滑动窗口，计数放在 Redis 的有序集合里（app/redis_conn.py）。

    一次事务里：删掉一小时以前的 → 记下这一次 → 数一数、看最早的一次。超了就把这一次删掉、算还要等多久。
    几个进程同时到时可能都先记上再删掉——只会让人多等一会儿，不会多放进来。
    """

    def __init__(self, client, clock=time.time):
        self.client, self.clock = client, clock

    def take(self, key: tuple, limit: int) -> float | None:
        now = self.clock()
        name = "cradle:rate:" + ":".join(str(k) for k in key)
        member = f"{now:.6f}:{uuid.uuid4().hex}"
        pipe = self.client.pipeline()
        pipe.zremrangebyscore(name, 0, now - WINDOW)
        pipe.zadd(name, {member: now})
        pipe.zcard(name)
        pipe.zrange(name, 0, 0, withscores=True)
        pipe.expire(name, int(WINDOW) + 60)
        _, _, count, oldest, _ = pipe.execute()
        if count > limit:
            self.client.zrem(name, member)
            return WINDOW - (now - oldest[0][1])
        return None


def active_limiter():
    """设了 REDIS_URL 用 Redis 计数，否则用内存里的。"""
    client = redis_client()
    return RedisLimiter(client) if client is not None else limiter


def limit_for(bucket: str) -> int:
    env, default, _ = LIMITS[bucket]
    raw = os.getenv(env, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default  # 写错了不让整个接口坏掉：按默认值


def rate_limit(bucket: str):
    """接口的依赖：dependencies=[rate_limit("ask")]。按登录用户计数。"""
    what = LIMITS[bucket][2]

    def check(user: CurrentUser) -> None:
        n = limit_for(bucket)
        if n <= 0:
            return
        who = getattr(user, "id", None) or user.email
        try:
            wait = active_limiter().take((bucket, who), n)
        except RedisError:  # Redis 连不上：退回内存计数，不让限流把调用模型的接口全挡住
            logger.warning(
                "Redis unavailable; rate limit counted in memory", exc_info=True
            )
            wait = limiter.take((bucket, who), n)
        if wait is not None:
            minutes = max(1, math.ceil(wait / 60))
            raise RateLimited(
                f"You have reached the limit of {n} {what} per hour. "
                f"Please try again in about {minutes} minute{'s' if minutes > 1 else ''}.",
                math.ceil(wait),
            )

    return Depends(check)
