"""rerank 对照实验脚本（scripts/evaluate_rerank.py）的几个小函数。真正的实验要在 Mac 上用真实因子库和模型跑。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import evaluate_rerank as er

from app.agent.retrieve import Candidate, FactorIndex


def cand(
    i: int, name: str, source: str = "ecoinvent", about: str | None = None
) -> Candidate:
    return Candidate(i, f"E{i:05d}", name, "kWh", "SG", source, about)


INDEX = FactorIndex(
    [cand(i, f"electricity, low voltage {i}") for i in range(30)]
    + [cand(100 + i, f"tap water {i}") for i in range(30)]
    + [cand(200, "SG grid", "SEFR", "Grid electricity emission factor, Singapore")]
)


def test_scale_one_is_exactly_the_system_search():
    assert er.pool(INDEX, "electricity", "kWh", ["grid"], 1) == INDEX.search(
        "electricity", "kWh", ["grid"]
    )
    wide = er.pool(INDEX, "electricity", "kWh", ["grid"], 3)
    assert len(wide) > len(er.pool(INDEX, "electricity", "kWh", ["grid"], 1))


def test_rerank_orders_by_score_and_keeps_ties_in_order():
    cands = [
        cand(1, "tap water"),
        cand(2, "electricity grid"),
        cand(3, "electricity, grid mix"),
    ]
    out = er.rerank(er.OverlapScorer(), "grid electricity", cands)
    assert [c.id for c in out] == [2, 3, 1]
    assert er.rerank(er.OverlapScorer(), "x", []) == []


def test_doc_text_shows_unit_and_what_a_short_name_means():
    assert (
        er.doc_text(INDEX.local[0])
        == "SG grid (kWh) — Grid electricity emission factor, Singapore"
    )


def test_first_hit_counts_from_zero():
    found = [cand(1, "a"), cand(2, "b")]
    identity = lambda code: code
    assert er.first_hit(found, {"E00002"}, identity) == 1
    assert er.first_hit(found, {"E00009"}, identity) is None
