"""方法知识库的向量存在哪里（12/25 pgvector）。

为什么：以前每个进程（后端、worker）启动后第一次被问方法问题时，都要把 40 节方法说明重新算一遍向量，
重启一次算一次；向量也只在这个进程的内存里。现在向量存进数据库：
- 按 (模型, 这一节文字的指纹) 存：文档没改就直接读；改了哪一节只重算那一节；删掉的小节顺手清掉
- PostgreSQL（部署）：pgvector 的 vector 列 + HNSW 索引，“和问题最像的几节”由数据库按余弦距离排出来
  （`ORDER BY embedding <=> 问题向量`），以后知识库变大也不用把所有向量读进 Python
- SQLite（本机）：同一张表存 JSON，读进内存后在 Python 里算相似度（几十条很快）
- 数据库用不了（没这张表、没装 pgvector、连不上）→ 退回原来的内存做法，问答照常

类比：向量 = 每一节的“内容坐标”。以前每次开门营业都重新给书编坐标；现在坐标印在书脊上（数据库），
图书馆（PostgreSQL）还有按坐标排好的索引柜（HNSW），直接问“离这个坐标最近的几本”。
"""

from __future__ import annotations

import hashlib
import logging
import math
from typing import TYPE_CHECKING, Protocol

from sqlalchemy import delete, inspect, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models import EMBED_DIM, KbEmbedding

if TYPE_CHECKING:
    from app.agent.knowledge import Chunk, Embedder

log = logging.getLogger(__name__)


def embed_text(c: Chunk) -> str:
    return f"{c.section}. {c.text}"


def fingerprint(c: Chunk) -> str:
    return hashlib.sha256(embed_text(c).encode("utf-8")).hexdigest()


def unit(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


class VectorStore(Protocol):
    name: str  # memory / sqlite / pgvector（评估和日志里报告实际用的哪种）

    def rank(self, query: list[float]) -> list[int]:
        """所有小节按和问题的相似度从高到低排（返回小节编号）。"""
        ...


class MemoryStore:
    """原来的做法：向量只在这个进程的内存里。"""

    name = "memory"

    def __init__(self, chunks: list[Chunk], embedder: Embedder):
        self._vectors = [
            unit(v) for v in embedder.passages([embed_text(c) for c in chunks])
        ]

    def rank(self, query: list[float]) -> list[int]:
        q = unit(query)
        sims = [(dot(q, v), i) for i, v in enumerate(self._vectors)]
        return [i for _, i in sorted(sims, reverse=True)]


class DatabaseStore:
    """向量存在 kb_embedding 表。PostgreSQL 由数据库排序；SQLite 读出来在内存里排。"""

    def __init__(self, engine: Engine, chunks: list[Chunk], embedder: Embedder):
        self.engine = engine
        self.model = embedder.name
        self.postgres = engine.dialect.name == "postgresql"
        self.name = "pgvector" if self.postgres else engine.dialect.name
        self._index = {fingerprint(c): i for i, c in enumerate(chunks)}
        self.computed = self._sync(chunks, embedder)  # 这次新算了几节（测试、日志用）
        self._vectors: list[tuple[int, list[float]]] | None = None

    def _sync(self, chunks: list[Chunk], embedder: Embedder) -> int:
        with Session(self.engine) as s:
            stored = set(
                s.scalars(
                    select(KbEmbedding.content_hash).where(
                        KbEmbedding.model == self.model
                    )
                )
            )
            todo = [c for c in chunks if fingerprint(c) not in stored]
            if todo:
                vectors = [
                    unit(v) for v in embedder.passages([embed_text(c) for c in todo])
                ]
                if self.postgres and any(len(v) != EMBED_DIM for v in vectors):
                    raise ValueError(f"the vector column has {EMBED_DIM} dimensions")
                s.add_all(
                    KbEmbedding(
                        model=self.model,
                        content_hash=fingerprint(c),
                        source=c.source[:300],
                        embedding=v,
                    )
                    for c, v in zip(todo, vectors, strict=True)
                )
            # 文档里已经没有的小节（改过或删了）：删掉旧向量
            s.execute(
                delete(KbEmbedding).where(
                    KbEmbedding.model == self.model,
                    KbEmbedding.content_hash.not_in(list(self._index)),
                )
            )
            s.commit()
        return len(todo)

    def rank(self, query: list[float]) -> list[int]:
        q = unit(query)
        if self.postgres:
            literal = "[" + ",".join(repr(x) for x in q) + "]"
            with self.engine.connect() as conn:
                rows = conn.execute(
                    text(
                        "SELECT content_hash FROM kb_embedding WHERE model = :model "
                        "ORDER BY embedding <=> CAST(:q AS vector) LIMIT :n"
                    ),
                    {"model": self.model, "q": literal, "n": len(self._index)},
                ).scalars()
                return [self._index[h] for h in rows if h in self._index]
        if self._vectors is None:  # SQLite：第一次读进内存
            with Session(self.engine) as s:
                rows = s.execute(
                    select(KbEmbedding.content_hash, KbEmbedding.embedding).where(
                        KbEmbedding.model == self.model
                    )
                ).all()
            self._vectors = [(self._index[h], v) for h, v in rows if h in self._index]
        sims = [(dot(q, v), i) for i, v in self._vectors]
        return [i for _, i in sorted(sims, reverse=True)]


def make_store(
    chunks: list[Chunk], embedder: Embedder, engine: Engine | None = None
) -> VectorStore:
    """能用数据库就用数据库，用不了就退回内存（写一条警告，问答不受影响）。"""
    if engine is None:
        from app.db import engine as default_engine

        engine = default_engine
    try:
        if not inspect(engine).has_table("kb_embedding"):
            raise LookupError("no kb_embedding table (run alembic upgrade head)")
        store = DatabaseStore(engine, chunks, embedder)
        log.info(
            "Method-note vectors: %s (%d newly computed)", store.name, store.computed
        )
        return store
    except (SQLAlchemyError, LookupError, ValueError) as e:
        log.warning("Method-note vectors stay in memory: %s", e)
        return MemoryStore(chunks, embedder)
