"""评估方法论知识库的检索：20 道题，比较 BM25、向量、混合（RRF）谁把对的小节排在前面（12/14）。

和 12/2 的因子检索实验一样，先看数据再决定默认用哪种（knowledge.py 的 KB_RETRIEVAL）。
每道题写明“应该找到哪一节”；报告 Hit@1、Hit@3（对的那节在前 1 / 前 3）和 MRR（对的那节排第 r → 1/r 的平均）。
题目按研究员会怎么问来写，故意少用文档里的原词（否则 BM25 一定占便宜）。

用法（Mac 上；第一次会下载 bge-small，约 70 MB）：
  uv run --extra rag scripts/evaluate_knowledge.py
  uv run --extra rag scripts/evaluate_knowledge.py --model BAAI/bge-base-en-v1.5 --show-misses
没装 fastembed 时只报 BM25。不调 LLM、不读数据库、不花钱。
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.agent.knowledge import (
    DEFAULT_MODEL,
    FastEmbedder,
    KnowledgeBase,
    load_chunks,
)

# (问题, 应该找到的小节标题；两节都算对时写成元组)
QUESTIONS = [
    ("How sure are we about the total? How is the 95% interval worked out?", "Uncertainty range"),
    ("Which activity should I improve first to make the range narrower?", "Which flows widen the range"),
    ("Does the range include uncertainty in the emission factors themselves?", "Limits of the uncertainty range"),
    ("How are the data quality scores suggested for each activity?", "Data quality rating (DQR)"),
    ("Why is purchased electricity counted as Scope 2?", "How the scope is assigned"),
    ("Why is business travel by car marked for checking?", "How the scope is assigned"),
    ("What do Scope 1, 2 and 3 mean?", "Scope 1, 2 and 3"),
    ("Why can't I see a water use result for the Singapore factors?", "Impact categories"),
    ("Can we show ecoinvent numbers in a public demo?", "Licensing of ecoinvent data"),
    ("What does a confidence of 0.85 mean for a suggested factor?", "Confidence and the review threshold"),
    ("Does the system remember factors I picked before?", "Correction memory"),
    ("Is our company data sent to the AI model?", "What is sent to the language model"),
    ("Why is an activity missing from the total?", ("Which flows are counted", "Completeness")),
    ("How is the footprint per functional unit calculated?", ("Formula", "Functional unit and reference flow")),
    ("What happens if I pick the second suggested factor instead?", "Sensitivity to the factor choice"),
    ("How do I convert litres of diesel into energy for the factor?", "Unit conversion between activity and factor"),
    ("How is a company-wide electricity bill shared out to one contract?", "Allocation"),
    ("Why don't we model how the electricity itself is generated?", "Foreground and background data"),
    ("Does the AI calculate the numbers in the results?", "What the AI does and what code does"),
    ("Has the calculation been checked against the experts' spreadsheets?", "Checking against expert results"),
]  # fmt: skip


def evaluate(
    base: KnowledgeBase, mode: str, show_misses: bool
) -> tuple[float, float, float]:
    h1 = h3 = rr = 0.0
    for q, want in QUESTIONS:
        order = [base.chunks[i].section for i, _ in base.ranking(q, mode)]
        wants = (want,) if isinstance(want, str) else want
        ranks = [order.index(w) + 1 for w in wants if w in order]
        rank = min(ranks) if ranks else None
        h1 += rank == 1
        h3 += rank is not None and rank <= 3
        rr += 1 / rank if rank else 0
        if show_misses and rank != 1:
            print(f"    [{mode}] #{rank}: {q}\n           got: {order[0]}")
    n = len(QUESTIONS)
    return h1 / n, h3 / n, rr / n


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--show-misses", action="store_true")
    args = ap.parse_args()

    chunks = load_chunks()
    sections = {c.section for c in chunks}
    unknown = {
        w for _, want in QUESTIONS for w in ((want,) if isinstance(want, str) else want)
    } - sections
    if unknown:
        sys.exit(f"Questions point to sections that do not exist: {sorted(unknown)}")
    try:
        embedder = FastEmbedder(args.model)
    except Exception as e:  # noqa: BLE001 — 没装 fastembed / 下载失败
        print(f"No embedding model ({e}); BM25 only.")
        embedder = None
    base = KnowledgeBase(chunks, embedder, "hybrid")
    modes = ["bm25", "dense", "hybrid"] if embedder else ["bm25"]
    print(
        f"{len(QUESTIONS)} questions, {len(chunks)} sections, model: {embedder.name if embedder else '-'}"
    )
    print(f"{'mode':<8}{'Hit@1':>8}{'Hit@3':>8}{'MRR':>8}")
    for mode in modes:
        h1, h3, mrr = evaluate(base, mode, args.show_misses)
        print(f"{mode:<8}{h1:>8.0%}{h3:>8.0%}{mrr:>8.2f}")


if __name__ == "__main__":
    main()
