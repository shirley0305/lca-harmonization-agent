"""方法论知识库检索（RAG 的 R）：问答 Agent 回答“系统怎么算 / 为什么这样做”时查 docs/methodology/。

为什么需要：Ask 的工具只会查“这份研究的数据”（总量、热点、审核…）。研究员还常问方法问题——
“95% 范围是怎么算的？”“为什么 SEFR 因子没有用水指标？”。以前模型只能凭自己的印象答，可能和系统实际做法不一样；
现在先检索方法说明，再照着回答，并注明出自哪一节（类比：开卷考试，答案要写出处页码）。

做法（12/14）：
- 文档按 “## 小节” 切块：一节讲一件事，切出来的块天然完整（不按固定字数切，免得把一句话切断）
- 两种检索：BM25（关键词，同因子检索）和向量（bge-small，fastembed，本地 ONNX 小模型，不调 API、不花钱）
- 混合：两种排名用 RRF 合并（排名第 r 的得 1 / (60 + r)），和 12/2 检索实验同一方法
- 向量是可选的：没装 fastembed（`uv sync --extra rag`）或模型下载失败 → 自动只用 BM25，功能照常
- 12/25：向量存进数据库（PostgreSQL 用 pgvector + HNSW），不用每次启动重算，见 vector_store.py
- 用哪种由 KB_RETRIEVAL 决定（bm25 / dense / hybrid，默认 hybrid）；scripts/evaluate_knowledge.py 用 20 道题比较三种
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from app.agent.retrieve import BM25
from app.agent.vector_store import MemoryStore, VectorStore, make_store

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[3]
KB_DIR = ROOT / "docs" / "methodology"
MODES = ("bm25", "dense", "hybrid")
RRF_K = 60  # RRF 常数（论文常用值）
DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"


@dataclass(frozen=True)
class Chunk:
    path: str  # 相对仓库根目录，如 docs/methodology/07-data-quality-and-uncertainty.md
    title: str  # 文档标题（# 那一行）
    section: str  # 小节标题（## 那一行）
    text: str

    @property
    def source(self) -> str:
        return f"{self.title} › {self.section}"


def load_chunks(folder: Path = KB_DIR) -> list[Chunk]:
    """每份 .md 按 “## ” 切块；没有小节的文档整份算一块。"""
    chunks: list[Chunk] = []
    for f in sorted(folder.glob("*.md")):
        raw = f.read_text("utf-8")
        title_m = re.search(r"^# (.+)$", raw, re.MULTILINE)
        title = title_m.group(1).strip() if title_m else f.stem
        try:
            rel = f.resolve().relative_to(ROOT).as_posix()
        except ValueError:  # 测试用的临时文件夹
            rel = f.name
        parts = re.split(r"^## (.+)$", raw, flags=re.MULTILINE)
        if len(parts) == 1:
            body = re.sub(r"^# .+$", "", raw, flags=re.MULTILINE).strip()
            if body:
                chunks.append(Chunk(rel, title, title, body))
            continue
        for section, body in zip(parts[1::2], parts[2::2], strict=True):
            if body.strip():
                chunks.append(Chunk(rel, title, section.strip(), body.strip()))
    return chunks


class Embedder(Protocol):
    name: str

    def passages(self, texts: list[str]) -> list[list[float]]: ...

    def queries(self, texts: list[str]) -> list[list[float]]: ...


class FastEmbedder:
    """fastembed：ONNX 跑的小模型（bge-small 约 70 MB，第一次用时下载），不用装 PyTorch。"""

    def __init__(self, model: str = DEFAULT_MODEL):
        from fastembed import TextEmbedding  # 可选依赖：没装时由调用方退回 BM25

        self.name = model
        self._model = TextEmbedding(model_name=model)

    def passages(self, texts: list[str]) -> list[list[float]]:
        return [list(map(float, v)) for v in self._model.passage_embed(texts)]

    def queries(self, texts: list[str]) -> list[list[float]]:
        return [list(map(float, v)) for v in self._model.query_embed(texts)]


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float  # 只用来排序：不同模式的分数不能互相比较


class KnowledgeBase:
    def __init__(
        self,
        chunks: list[Chunk],
        embedder: Embedder | None = None,
        mode: str = "hybrid",
        store_factory: Callable[[list[Chunk], Embedder], VectorStore] | None = None,
    ):
        if mode not in MODES:
            raise ValueError(f"KB_RETRIEVAL must be one of {', '.join(MODES)}")
        self.chunks = chunks
        self.embedder = embedder
        # 没有向量模型时只能用 BM25：记下实际用的模式，接口和评估里如实报告
        self.mode = mode if embedder is not None else "bm25"
        self._bm25 = BM25([f"{c.title} {c.section} {c.text}" for c in chunks])
        # 12/25 向量存在哪由 store_factory 决定（默认内存；正式运行用数据库，见 vector_store.py）
        self._store_factory = store_factory or MemoryStore
        self._store: VectorStore | None = None

    @property
    def store(self) -> str:
        """实际用的向量存储（memory / sqlite / pgvector）；还没用过向量时为 none。"""
        return self._store.name if self._store else "none"

    def _dense_rank(self, query: str) -> list[int]:
        if self.embedder is None:  # 不用 assert：python -O 会把它去掉（Bandit B101）
            raise RuntimeError("No embedding model: use BM25.")
        if self._store is None:  # 第一次用时才准备（读数据库里的向量，缺的才算）
            self._store = self._store_factory(self.chunks, self.embedder)
        return self._store.rank(self.embedder.queries([query])[0])

    def ranking(self, query: str, mode: str | None = None) -> list[tuple[int, float]]:
        """返回 (块编号, 分数)，分数高的在前。"""
        mode = mode or self.mode
        if mode != "bm25" and self.embedder is None:
            mode = "bm25"
        n = len(self.chunks)
        if mode == "bm25":
            order = self._bm25.top(query, n)
            return [(i, 1 / (r + 1)) for r, i in enumerate(order)]
        dense = self._dense_rank(query)
        if mode == "dense":
            return [(i, 1 / (r + 1)) for r, i in enumerate(dense)]
        scores: dict[int, float] = {}
        for order in (self._bm25.top(query, n), dense):
            for r, i in enumerate(order):
                scores[i] = scores.get(i, 0.0) + 1 / (RRF_K + r + 1)
        return sorted(scores.items(), key=lambda x: -x[1])

    def search(self, query: str, k: int = 3, mode: str | None = None) -> list[Hit]:
        if not query.strip():
            return []
        return [Hit(self.chunks[i], s) for i, s in self.ranking(query, mode)[:k]]


def make_embedder() -> Embedder | None:
    """KB_RETRIEVAL=bm25 → 不用向量；否则试着加载 fastembed，失败就退回 BM25（写一条警告）。"""
    if os.getenv("KB_RETRIEVAL", "hybrid") == "bm25":
        return None
    try:
        return FastEmbedder(os.getenv("KB_EMBED_MODEL", DEFAULT_MODEL))
    except Exception as e:  # noqa: BLE001 — 没装 fastembed、下载失败、模型名写错：都不该让问答坏掉
        log.warning("Methodology search falls back to BM25: %s", e)
        return None


@lru_cache(maxsize=1)
def knowledge_base() -> KnowledgeBase:
    """整个进程共用一个（文档只在启动后第一次用时读）。"""
    return KnowledgeBase(
        load_chunks(),
        make_embedder(),
        os.getenv("KB_RETRIEVAL", "hybrid"),
        store_factory=make_store,  # 12/25 向量存进数据库（PostgreSQL 用 pgvector）
    )
