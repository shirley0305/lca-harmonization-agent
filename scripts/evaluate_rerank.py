"""实验：因子检索加 rerank（cross-encoder 重排），跟现在的 BM25 + LLM 关键词比（12/25，提升计划 11）。

为什么做：badcase 归因里 26% 是“没检索到”、74% 是“检索到了但排错”。检索给 LLM 的候选最多 40 条；
rerank 的想法是**先多取（比如 120 条），再用一个更细的模型把最像的 40 条挑出来**——
BM25 只数共同的词，cross-encoder 把“活动 + 候选因子”一起读，能看出 “grid electricity” 和 “electricity, low voltage” 是一回事。
类比：BM25 是按关键词海选，rerank 是面试官逐个面谈，LLM 是最后拍板的人。

这个脚本回答三个问题（都不调 LLM：查询扩展用 outputs/match_llm_cache.json 里缓存的回答）：
  1. 同样给 LLM 40 条候选，“多取再重排”能不能让专家选的因子更多地进入这 40 条（召回率）？
  2. 能不能只给 LLM 20 条而召回不变（prompt 少一半 → 省 token）？
  3. 只用 reranker、不要 LLM 排序，第 1 名 / 前 3 名命中多少？（对照 LLM 的 Top-1 / Top-3）

判分和 evaluate_matching.py 一样（严格命中：ecoinvent 按名称，SEFR / 文献按同义组）。只读，不改系统代码。

用法（Mac 上，第一次下载模型）：
  uv run --extra rag scripts/evaluate_rerank.py                                   # 默认 MiniLM-L-12（约 120 MB）
  uv run --extra rag scripts/evaluate_rerank.py --model BAAI/bge-reranker-base    # 大一些（约 1 GB），慢几倍
  --pool 80,120   多取几条再重排（逗号分隔，可以比较几种）
  --publish       把汇总数字写进 docs/evaluation/rerank.json（只有数字，可以公开）
"""

import argparse
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

from evaluate_matching import BASELINE, read_csv, system_expansions
from sqlalchemy import select

from app.agent.retrieve import MAX_CANDIDATES, Candidate, factor_index
from app.agent.scrub import scrub
from app.db import SessionLocal
from app.models import EmissionFactor
from app.units import standardize

PUBLIC = ROOT / "docs" / "evaluation" / "rerank.json"
# 系统的名额：原活动名 本地 8 + ecoinvent 12；每个 LLM 关键词 本地 4 + ecoinvent 8
QUOTAS = (8, 12, 4, 8)
KEEP = 30  # 保守做法里系统原样保留的前几条


class CrossEncoder:
    """fastembed 的 TextCrossEncoder（ONNX，不用 PyTorch）：给（问题, 文档）一对打一个相关分数。"""

    def __init__(self, model: str):
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self.name = model
        self.model = TextCrossEncoder(model_name=model)

    def scores(self, query: str, docs: list[str]) -> list[float]:
        return [float(s) for s in self.model.rerank(query, docs, batch_size=64)]


class OverlapScorer:
    """只用来检查脚本流程（没有模型时）：共同词的个数。结果没有意义。"""

    name = "overlap-test"

    def scores(self, query: str, docs: list[str]) -> list[float]:
        q = set(re.findall(r"[a-z0-9]+", query.lower()))
        return [float(len(q & set(re.findall(r"[a-z0-9]+", d.lower())))) for d in docs]


def doc_text(f: Candidate) -> str:
    """给 reranker 看的候选因子：名字 + 单位 + 参考产品（文献 / SEFR 因子名字常很短，参考产品说明它是什么）。"""
    about = f" — {f.reference_product}" if f.reference_product else ""
    return f"{f.name} ({f.unit}){about}"


def pool(index, name: str, unit: str, queries, scale: float) -> list[Candidate]:
    """和系统一样的检索，只是每种名额都放大 scale 倍（scale = 1 就是系统本身）。"""
    kl, ke, ql, qe = (max(1, round(k * scale)) for k in QUOTAS)
    return index.search(
        name, unit, queries, k_local=kl, k_eco=ke, q_local=ql, q_eco=qe,
        limit=round(MAX_CANDIDATES * scale),
    )  # fmt: skip


def rerank(scorer, query: str, cands: list[Candidate]) -> list[Candidate]:
    if not cands:
        return []
    s = scorer.scores(query, [doc_text(f) for f in cands])
    order = sorted(range(len(cands)), key=lambda i: (-s[i], i))  # 同分保持原来的顺序
    return [cands[i] for i in order]


def first_hit(found: list[Candidate], truth: set[str], identity) -> int | None:
    """专家的因子排在第几（从 0 数）；没有 = None。"""
    for r, f in enumerate(found):
        if identity(f.code) in truth:
            return r
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Xenova/ms-marco-MiniLM-L-12-v2")
    ap.add_argument("--pool", default="80,120", help="多取几条再重排，逗号分隔")
    ap.add_argument(
        "--test-scorer",
        action="store_true",
        help="不下载模型，只检查脚本流程（结果无意义）",
    )
    ap.add_argument("--publish", action="store_true")
    args = ap.parse_args()
    scorer = OverlapScorer() if args.test_scorer else CrossEncoder(args.model)
    pools = [int(p) for p in args.pool.split(",")]

    acts = read_csv("activities.csv")
    answers = {
        r["activity_id"]: r["expert_factor_ids"].split(";")
        for r in read_csv("answers.csv")
    }
    alias = {
        fid: g["group"]
        for g in read_csv("factor_aliases.csv")
        for fid in g["factor_ids"].split(";")
    }
    with SessionLocal() as session:
        names = dict(
            session.execute(select(EmissionFactor.code, EmissionFactor.name)).all()
        )
        index = factor_index(session)

    def identity(code: str) -> str:
        return (
            "E:" + names.get(code, code)
            if code.startswith("E")
            else "G:" + alias.get(code, code)
        )

    truth = {
        a["activity_id"]: {identity(c) for c in answers[a["activity_id"]]} for a in acts
    }
    expansions = system_expansions(acts)  # 缓存里有就不调 LLM

    rows = []  # 每个活动：各种做法下专家因子排第几
    started = time.time()
    for n, a in enumerate(acts, 1):
        _, std_unit = standardize(1.0, a["unit"])
        name, unit = scrub(a["activity"]), std_unit or a["unit"]
        queries = expansions.get(a["activity_id"], ())
        t = truth[a["activity_id"]]
        system = pool(index, name, unit, queries, 1)
        row = {
            "system": first_hit(system, t, identity),
            "system_reranked": first_hit(
                rerank(scorer, f"{name} ({unit})", system), t, identity
            ),
        }
        kw_query = (
            f"{name} ({unit}); related: {', '.join(queries)}"
            if queries
            else f"{name} ({unit})"
        )
        for p in pools:
            wide = pool(index, name, unit, queries, p / MAX_CANDIDATES)
            row[f"wide{p}"] = first_hit(wide, t, identity)  # 多取的池子本身有没有
            ranked = rerank(scorer, f"{name} ({unit})", wide)
            row[f"rerank{p}"] = first_hit(ranked, t, identity)
            # reranker 也看 LLM 关键词（关键词里常有材料、用途，比如 “chair” → “steel”）
            row[f"kw{p}"] = first_hit(rerank(scorer, kw_query, wide), t, identity)
            # 保守做法：系统的前 30 条不动，剩下 10 个名额由重排后的池子补
            keep = system[:KEEP]
            ids = {f.id for f in keep}
            row[f"mix{p}"] = first_hit(
                keep + [f for f in ranked if f.id not in ids], t, identity
            )
        rows.append(row)
        if n % 50 == 0:
            print(
                f"  {n}/{len(acts)} activities, {time.time() - started:.0f} s",
                flush=True,
            )
    seconds = time.time() - started

    total = len(rows)

    def within(key: str, k: int) -> int:
        return sum(1 for r in rows if r[key] is not None and r[key] < k)

    def pct(k: int) -> str:
        return f"{k}/{total} = {k / total:.1%}"

    print(
        f"\nReranker: {scorer.name}; {total} activities; {seconds:.0f} s for all reranking"
    )
    print("\n1. Recall with the same 40 candidates for the LLM")
    lines = [("system (BM25 + LLM keywords)", "system", MAX_CANDIDATES)]
    for p in pools:
        lines += [
            (f"take {p}, rerank, keep 40", f"rerank{p}", 40),
            (f"take {p}, rerank with keywords", f"kw{p}", 40),
            (f"system top {KEEP} + {p} reranked", f"mix{p}", 40),
            (f"  (take {p}, no rerank: ceiling)", f"wide{p}", p),
        ]
    for label, key, k in lines:
        print(f"  {label:34s} {pct(within(key, k)):>16s}")
    print("\n2. Fewer candidates for the LLM (shorter prompt)")
    for k in (30, 20):
        print(f"  {'system, first ' + str(k):34s} {pct(within('system', k)):>16s}")
        for p in pools:
            print(
                f"  {f'take {p}, rerank, keep {k}':34s} {pct(within(f'rerank{p}', k)):>16s}"
            )
            print(
                f"  {f'take {p}, rerank+keywords, keep {k}':34s} {pct(within(f'kw{p}', k)):>16s}"
            )
    print("\n3. Reranker alone as the ranker (no LLM)")
    best = f"rerank{pools[-1]}"
    print(
        f"  {'Top-1 / Top-3, system candidates':34s} {pct(within('system_reranked', 1)):>16s} / {pct(within('system_reranked', 3))}"
    )
    print(
        f"  {f'Top-1 / Top-3, take {pools[-1]}':34s} {pct(within(best, 1)):>16s} / {pct(within(best, 3))}"
    )
    if BASELINE.exists():
        b = json.loads(BASELINE.read_text("utf-8"))
        print(
            f"  LLM ranking (baseline, {b.get('model')}): Top-1 {b.get('top1')}%, Top-3 {b.get('top3')}%, recall {b.get('recall')}%"
        )

    if args.publish and not args.test_scorer:

        def share(key: str, k: int) -> float:
            return round(within(key, k) / total, 3)

        summary = {
            "model": scorer.name,
            "activities": total,
            "recall_at_40": {
                "system": share("system", 40),
                **{f"take_{p}_rerank": share(f"rerank{p}", 40) for p in pools},
                **{f"take_{p}_rerank_keywords": share(f"kw{p}", 40) for p in pools},
                **{
                    f"system_top{KEEP}_plus_{p}_reranked": share(f"mix{p}", 40)
                    for p in pools
                },
                **{f"ceiling_{p}": share(f"wide{p}", p) for p in pools},
            },
            "recall_at_20": {
                "system": share("system", 20),
                **{f"take_{p}_rerank": share(f"rerank{p}", 20) for p in pools},
                **{f"take_{p}_rerank_keywords": share(f"kw{p}", 20) for p in pools},
            },
            "reranker_alone": {
                "top1": share(best, 1),
                "top3": share(best, 3),
            },
            "seconds": round(seconds),
        }
        PUBLIC.write_text(json.dumps(summary, indent=2) + "\n", "utf-8")
        print(f"\nWrote {PUBLIC.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
