"""LangGraph checkpoint 存在哪（报告草稿用，12/21）。

- 本机（主数据库是 SQLite）：单独一个文件 data/checkpoints.db（可用 CHECKPOINT_DB 改）。不和 data/app.db
  共用一个文件：报告在后台写的时候，接口还在读写主库，分开就不会抢 SQLite 的写锁（12/7 的教训）。
- 部署（DATABASE_URL 是 PostgreSQL）：存进同一个 Postgres（LangGraph 自己建的几张表）。
- 测试：接口用依赖注入换成内存版（InMemorySaver），不碰任何文件。
"""

import os
import sqlite3
import threading
from pathlib import Path

from app.db import DATABASE_URL, ROOT_DIR

_saver = None
_lock = threading.Lock()


def checkpointer():
    """整个进程共用一个（第一次用到时才建）。"""
    global _saver
    with _lock:
        if _saver is None:
            _saver = _make()
        return _saver


def _make():
    if DATABASE_URL.startswith("postgresql"):
        from langgraph.checkpoint.postgres import PostgresSaver
        from psycopg import Connection
        from psycopg.rows import dict_row

        url = DATABASE_URL.replace("postgresql+psycopg://", "postgresql://")
        conn = Connection.connect(
            url, autocommit=True, prepare_threshold=0, row_factory=dict_row
        )
        saver = PostgresSaver(conn)
    else:
        from langgraph.checkpoint.sqlite import SqliteSaver

        path = Path(os.getenv("CHECKPOINT_DB", ROOT_DIR / "data" / "checkpoints.db"))
        path.parent.mkdir(parents=True, exist_ok=True)
        saver = SqliteSaver(sqlite3.connect(path, check_same_thread=False))
    saver.setup()
    return saver
