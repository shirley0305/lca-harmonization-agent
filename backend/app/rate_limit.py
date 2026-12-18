"""给会调用大模型的接口限流（12/16）：每个用户每小时最多问几次、跑几次 Agent。

为什么要：问答和 Agent 运行每次都花 LLM 的钱（key 是自己的）。部署到网上时，一个账号反复点就能把额度用光
（不管是故意的还是脚本出错）。登录接口已有“输错 5 次锁 15 分钟”，这里补上调用模型的接口。

做法：滑动窗口——记下每个用户最近一小时里每次调用的时间，满了就拒绝（429 + Retry-After），
说明还要等多久。上限在 .env 里调，设 0 = 不限：
  RATE_LIMIT_ASK_PER_HOUR=60     问答（/ask、/ask/stream），每个问题算一次
  RATE_LIMIT_AGENT_PER_HOUR=20   启动分类 / 因子匹配（一次运行会对很多条活动调用模型）
记在内存里：服务器只跑一个进程（见 backend/Dockerfile），重启后清零——够用；以后多进程 / 多台机器再换成 Redis。
猜表头（/files/columns）不限：规则认不出的列才问模型，只发列标题，很便宜。
"""

import math
import os
import threading
import time
from collections import deque

from fastapi import Depends

from app.auth import CurrentUser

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
        wait = limiter.take((bucket, who), n)
        if wait is not None:
            minutes = max(1, math.ceil(wait / 60))
            raise RateLimited(
                f"You have reached the limit of {n} {what} per hour. "
                f"Please try again in about {minutes} minute{'s' if minutes > 1 else ''}.",
                math.ceil(wait),
            )

    return Depends(check)
