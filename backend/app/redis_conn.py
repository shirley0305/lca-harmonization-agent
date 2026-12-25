"""Redis 连接（12/23，11 号计划：任务队列、限流计数、模型回答缓存）。

设了 REDIS_URL 才用 Redis；没设（本机开发、测试）一切照旧：Agent 运行在后端进程里跑、限流记在内存、不缓存。
为什么 Redis 是可选的：单进程的本机开发用不着它，多装一个服务只会增加门槛；部署（多进程、多台机器）时才需要。

类比：Redis 像办公室里大家共用的白板——几个进程（后端、worker）都能看到同一份计数、同一个待办队列、同一份缓存；
不用它时，每个进程只有自己的便签本。
"""

import os

from redis import Redis

_client: Redis | None = None
_configured = False


def redis_client() -> Redis | None:
    """REDIS_URL 对应的连接（同一进程共用一个；连接池由 redis 库管）；没设 → None。"""
    global _client, _configured
    if not _configured:
        url = os.getenv("REDIS_URL", "").strip()
        _client = Redis.from_url(url) if url else None
        _configured = True
    return _client


def use_redis(client: Redis | None) -> None:
    """测试用：换成 fakeredis（None = 恢复成按环境变量）。"""
    global _client, _configured
    _client, _configured = client, client is not None
