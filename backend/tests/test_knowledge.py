"""方法论知识库检索（backend/app/agent/knowledge.py）。向量模型用假的（测试不下载模型）。"""

import builtins

import pytest

from app.agent import knowledge as kb
from app.agent.knowledge import Chunk, KnowledgeBase, load_chunks


class WordEmbedder:
    """假向量：每个词一维（只认几个词），够检查“向量排名”和“RRF 合并”的流程。"""

    name = "fake"
    WORDS = ("range", "uncertainty", "scope", "electricity", "memory", "licence")

    def _one(self, text: str) -> list[float]:
        t = text.lower()
        return [float(t.count(w)) + 1e-6 for w in self.WORDS]

    def passages(self, texts):
        return [self._one(t) for t in texts]

    queries = passages


def test_real_documents_split_into_sections():
    chunks = load_chunks()
    assert len({c.path for c in chunks}) == 9
    assert len(chunks) >= 30
    assert all(c.path.startswith("docs/methodology/") for c in chunks)
    assert all(c.text and c.section and c.title for c in chunks)
    unc = next(c for c in chunks if c.section == "Uncertainty range")
    assert unc.source == "Data quality and uncertainty › Uncertainty range"
    assert "Monte Carlo" in unc.text and "##" not in unc.text


def test_bm25_finds_the_right_section():
    base = KnowledgeBase(load_chunks(), embedder=None)
    assert base.mode == "bm25"  # 没有向量模型：如实退回
    top = base.search("How is the 95% range calculated? Monte Carlo", k=3)
    assert top[0].chunk.section == "Uncertainty range"
    scope = base.search("Why is electricity Scope 2?", k=3)
    assert any(h.chunk.title == "GHG scopes" for h in scope)
    assert base.search("   ") == []


def test_dense_and_hybrid_with_a_fake_embedder(tmp_path):
    (tmp_path / "a.md").write_text(
        "# A\n\n## Range\nThe uncertainty range uses Monte Carlo.\n\n"
        "## Scopes\nElectricity is scope 2.\n",
        "utf-8",
    )
    (tmp_path / "b.md").write_text(
        "# B\nCorrection memory remembers choices.\n", "utf-8"
    )
    chunks = load_chunks(tmp_path)
    assert [c.section for c in chunks] == ["Range", "Scopes", "B"]  # 没有小节：整份一块
    base = KnowledgeBase(chunks, WordEmbedder(), mode="hybrid")
    assert (
        base.search("uncertainty range", k=1, mode="dense")[0].chunk.section == "Range"
    )
    assert base.search("which scope is electricity", k=1)[0].chunk.section == "Scopes"
    hybrid = base.ranking("memory")
    assert hybrid[0][0] == 2 and len(hybrid) == 3  # RRF：两种排名都算进来
    with pytest.raises(ValueError):
        KnowledgeBase(chunks, None, mode="semantic")


def test_without_fastembed_falls_back_to_bm25(monkeypatch):
    real_import = builtins.__import__

    def no_fastembed(name, *args, **kwargs):
        if name == "fastembed":
            raise ImportError("No module named 'fastembed'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_fastembed)
    monkeypatch.delenv("KB_RETRIEVAL", raising=False)
    assert kb.make_embedder() is None
    monkeypatch.setenv("KB_RETRIEVAL", "bm25")
    assert kb.make_embedder() is None
    kb.knowledge_base.cache_clear()
    try:
        assert kb.knowledge_base().mode == "bm25"
    finally:
        kb.knowledge_base.cache_clear()


def test_chunk_source_label():
    c = Chunk("docs/methodology/x.md", "Title", "Section", "text")
    assert c.source == "Title › Section"


def test_numbers_in_the_method_notes_match_the_code():
    """12/14：方法说明里写的关键数字要和代码一致——改了代码没改文档，问答就会照着旧文档说错。

    这里出错时：先确认哪一边是对的，再改另一边（docs/methodology/ 或代码）。
    """
    from app.agent.memory import MEMORY_CONFIDENCE
    from app.api.mappings import LOW_CONFIDENCE
    from app.uncertainty import DEFAULT_SCORE, RUNS

    text = {c.section: c.text for c in load_chunks()}
    assert f"{RUNS:,} runs" in text["Uncertainty range"]
    assert "2.5th and 97.5th percentiles" in text["Uncertainty range"]
    assert f"treated as {DEFAULT_SCORE}" in text["Limits of the uncertainty range"]
    assert f"below {LOW_CONFIDENCE}" in text["Confidence and the review threshold"]
    assert f"confidence {MEMORY_CONFIDENCE}" in text["Correction memory"]
    assert "Electricity is Scope 2" in text["How the scope is assigned"]
