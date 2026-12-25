"""方法知识库的向量存进数据库（12/25 pgvector，app/agent/vector_store.py）。

SQLite 的测试每次都跑；PostgreSQL + pgvector 的测试要设 TEST_POSTGRES_URL（CI 里有一个 pgvector 数据库服务）。
向量模型用假的：每个词按哈希落到 384 维里的一维（够检查“存了、读了、排序和内存一样”）。
"""

import hashlib
import os
import re

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.agent.knowledge import Chunk, KnowledgeBase, load_chunks
from app.agent.vector_store import DatabaseStore, MemoryStore, make_store
from app.db import make_engine
from app.models import EMBED_DIM, KbEmbedding


class HashEmbedder:
    name = "fake-hash"

    def __init__(self):
        self.embedded = 0  # 一共算了几段文字

    def _one(self, t: str) -> list[float]:
        v = [0.0] * EMBED_DIM
        for w in re.findall(r"[a-z0-9]+", t.lower()):
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % EMBED_DIM] += 1.0
        v[0] += 1e-6
        return v

    def passages(self, texts):
        self.embedded += len(texts)
        return [self._one(t) for t in texts]

    def queries(self, texts):
        return [self._one(t) for t in texts]


QUESTIONS = [
    "How is the 95% uncertainty range calculated?",
    "Which emission factors does electricity use in Singapore?",
    "What does Scope 3 include?",
]


@pytest.fixture
def sqlite_engine(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'kb.db'}")
    KbEmbedding.__table__.create(engine)
    return engine


def test_vectors_are_saved_once_and_rank_like_memory(sqlite_engine):
    chunks = load_chunks()
    emb = HashEmbedder()
    store = DatabaseStore(sqlite_engine, chunks, emb)
    assert store.name == "sqlite" and store.computed == len(chunks)
    memory = MemoryStore(chunks, HashEmbedder())
    for q in QUESTIONS:
        v = emb.queries([q])[0]
        assert store.rank(v) == memory.rank(v)
    # 另一个进程（或重启后）：全部从数据库读，一节也不重算
    again = HashEmbedder()
    assert (
        DatabaseStore(sqlite_engine, chunks, again).computed == 0
        and again.embedded == 0
    )


def test_only_changed_sections_are_recomputed_and_old_ones_removed(sqlite_engine):
    chunks = load_chunks()
    DatabaseStore(sqlite_engine, chunks, HashEmbedder())
    edited = [
        *chunks[:-1],
        Chunk(chunks[-1].path, chunks[-1].title, chunks[-1].section, "Rewritten text."),
    ]
    emb = HashEmbedder()
    assert DatabaseStore(sqlite_engine, edited, emb).computed == 1 and emb.embedded == 1
    with Session(sqlite_engine) as s:
        assert len(s.scalars(select(KbEmbedding)).all()) == len(chunks)  # 旧的那节已删


def test_falls_back_to_memory_without_the_table(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    store = make_store(load_chunks(), HashEmbedder(), engine)
    assert store.name == "memory"


def test_knowledge_base_uses_the_store(sqlite_engine):
    chunks = load_chunks()
    base = KnowledgeBase(
        chunks,
        HashEmbedder(),
        mode="dense",
        store_factory=lambda c, e: make_store(c, e, sqlite_engine),
    )
    assert base.store == "none"  # 用到向量时才准备
    hits = base.search("Monte Carlo uncertainty range", k=3)
    assert base.store == "sqlite"
    assert any("Uncertainty" in h.chunk.section for h in hits)


PG_URL = os.getenv("TEST_POSTGRES_URL")


@pytest.mark.skipif(
    not PG_URL, reason="set TEST_POSTGRES_URL to a PostgreSQL with pgvector"
)
def test_pgvector_ranks_in_the_database_like_memory():
    engine = create_engine(PG_URL)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(text("DROP TABLE IF EXISTS kb_embedding"))
    KbEmbedding.__table__.create(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE INDEX ix_kb_embedding_hnsw ON kb_embedding USING hnsw (embedding vector_cosine_ops)"
            )
        )
    try:
        chunks = load_chunks()
        emb = HashEmbedder()
        store = make_store(chunks, emb, engine)
        assert store.name == "pgvector" and store.computed == len(chunks)
        memory = MemoryStore(chunks, HashEmbedder())
        for q in QUESTIONS:
            v = emb.queries([q])[0]
            # HNSW 是近似检索：前几名要和精确计算一致（问答只取前 3 节）
            assert store.rank(v)[:3] == memory.rank(v)[:3]
        with Session(engine) as s:
            row = s.scalars(select(KbEmbedding)).first()
            assert len(row.embedding) == EMBED_DIM and isinstance(
                row.embedding[0], float
            )
        assert DatabaseStore(engine, chunks, HashEmbedder()).computed == 0
    finally:
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE kb_embedding"))
        engine.dispose()
