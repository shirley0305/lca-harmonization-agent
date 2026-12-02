"""实验：向量检索（embedding）和混合检索，跟现在的 BM25 比召回率（12/2 起，求职打磨 ①）。

为什么做：面试常问“为什么不用向量检索”。系统现在只用 BM25（关键词）+ LLM 查询扩展，召回 90%。
这个脚本回答三个问题：
  1. 只用原活动名时，向量检索 vs BM25，谁召回得多？
  2. 两者错的是不是同一批活动？（不一样 → 合起来有意义）
  3. 混合检索（BM25 + 向量，用 RRF 合并排名）加上 LLM 查询扩展后，能不能超过现在的 90%？

比较是公平的：每种方法给的候选名额一样（本地因子 8 + ecoinvent 12；带扩展时总数最多 40，同系统）。
判分和 evaluate_matching.py 完全一样（严格命中：ecoinvent 按名称，SEFR / 文献按同义组）。

只读：因子库从 DATABASE_URL（默认 data/app.db）读；查询扩展只用 outputs/match_llm_cache.json 里缓存的回答
（缓存里没有才会问 LLM）。不改系统代码。

用法（Mac 上；第一次会下载模型，bge-small 约 70 MB）：
  uv run --with fastembed scripts/evaluate_retrieval_dense.py
  uv run --with fastembed scripts/evaluate_retrieval_dense.py --model BAAI/bge-base-en-v1.5
  加 --show-diff 列出“只有 BM25 找到”和“只有向量找到”的活动
"""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

from evaluate_matching import OUT, read_csv, system_expansions
from sqlalchemy import select

from app.agent.retrieve import (
    MAX_CANDIDATES,
    clean_query,
    factor_index,
    with_synonyms,
)
from app.agent.scrub import scrub
from app.db import SessionLocal
from app.models import EmissionFactor
from app.units import standardize

K_LOCAL, K_ECO = 8, 12  # 原活动名的名额（同 FactorIndex.search）
Q_LOCAL, Q_ECO = 4, 8  # 每个 LLM 关键词的名额
RRF_K = 60  # RRF 的常数：排名第 r 的得分 1 / (60 + r)；60 是论文里的常用值
DEPTH = 100  # 合并前每种方法各取前 100 名


class FastEmbedder:
    """fastembed：ONNX 运行的小模型，不用装 PyTorch。query / passage 分开编码（bge 对查询加前缀）。"""

    def __init__(self, model: str):
        from fastembed import TextEmbedding

        self.name = model
        self.model = TextEmbedding(model_name=model)

    def passages(self, texts: list[str]) -> np.ndarray:
        return _normalize(
            np.array(list(self.model.passage_embed(texts, batch_size=256)))
        )

    def queries(self, texts: list[str]) -> np.ndarray:
        return _normalize(np.array(list(self.model.query_embed(texts))))


class HashEmbedder:
    """只用来检查脚本流程（没有模型时）：字符 3-gram 哈希成 256 维向量。结果没有意义。"""

    name = "hash-test"

    def _one(self, text: str) -> np.ndarray:
        v = np.zeros(256)
        t = f"  {text.lower()}  "
        for i in range(len(t) - 2):
            v[int(hashlib.md5(t[i : i + 3].encode()).hexdigest(), 16) % 256] += 1
        return v

    def passages(self, texts: list[str]) -> np.ndarray:
        return _normalize(np.array([self._one(t) for t in texts]))

    queries = passages


def _normalize(m: np.ndarray) -> np.ndarray:
    return m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-12)


def cached_passages(embedder, texts: list[str], label: str) -> np.ndarray:
    """因子的向量算一次存进 outputs/（2 万多条，Mac 上约一两分钟）；因子库或模型变了就重算。"""
    if isinstance(embedder, HashEmbedder):  # 测试用的不存文件
        return embedder.passages(texts)
    digest = hashlib.sha256(json.dumps([embedder.name, texts]).encode()).hexdigest()[
        :12
    ]
    slug = re.sub(r"[^a-z0-9]+", "-", embedder.name.lower())
    path = OUT / f"dense_{slug}_{label}_{digest}.npy"
    if path.exists():
        return np.load(path)
    m = embedder.passages(texts)
    OUT.mkdir(exist_ok=True)
    np.save(path, m)
    return m


class Pool:
    """一个候选池（ecoinvent 或本地），同时有 BM25 和向量两种排名。"""

    def __init__(self, factors, bm25, vectors: np.ndarray):
        self.factors, self.bm25, self.vectors = factors, bm25, vectors

    def rank_bm25(self, query: str, k: int) -> list[int]:
        return self.bm25.top(query, k)

    def rank_dense(self, qvec: np.ndarray, k: int) -> list[int]:
        scores = self.vectors @ qvec
        top = np.argpartition(-scores, min(k, len(scores) - 1))[:k]
        return [int(i) for i in top[np.argsort(-scores[top])]]

    def rank(self, method: str, query: str, qvec: np.ndarray, k: int) -> list[int]:
        if method == "bm25":
            return self.rank_bm25(query, k)
        if method == "dense":
            return self.rank_dense(qvec, k)
        # hybrid：RRF（Reciprocal Rank Fusion）——只看名次、不看分数，两种分数的尺度不同也能合并
        score: dict[int, float] = {}
        for ranking in (self.rank_bm25(query, DEPTH), self.rank_dense(qvec, DEPTH)):
            for r, i in enumerate(ranking):
                score[i] = score.get(i, 0.0) + 1 / (RRF_K + r + 1)
        return sorted(score, key=lambda i: -score[i])[:k]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="BAAI/bge-small-en-v1.5")
    ap.add_argument(
        "--test-embedder",
        action="store_true",
        help="不下载模型，只检查脚本流程（结果无意义）",
    )
    ap.add_argument(
        "--no-expand", action="store_true", help="不带 LLM 查询扩展（只比原活动名）"
    )
    ap.add_argument("--show-diff", action="store_true")
    args = ap.parse_args()

    embedder = HashEmbedder() if args.test_embedder else FastEmbedder(args.model)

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
        names = {
            c: nm
            for c, nm in session.execute(
                select(EmissionFactor.code, EmissionFactor.name)
            )
        }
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

    print(f"Embedding factors with {embedder.name} ...", flush=True)
    eco = Pool(
        index.eco,
        index._bm_eco,
        cached_passages(embedder, [f.name for f in index.eco], "eco"),
    )
    local_texts = [f"{f.name} {f.reference_product or ''}".strip() for f in index.local]
    local = Pool(
        index.local, index._bm_local, cached_passages(embedder, local_texts, "local")
    )

    queries = {}
    for a in acts:
        _, std_unit = standardize(1.0, a["unit"])
        queries[a["activity_id"]] = with_synonyms(
            f"{scrub(a['activity'])} {std_unit or a['unit']}"
        )
    qvecs = dict(zip(queries, embedder.queries(list(queries.values())), strict=True))

    expansions: dict[str, list[str]] = {}
    if not args.no_expand:
        expansions = system_expansions(acts)  # 有缓存就不调用 LLM
        extra = sorted(
            {clean_query(q) for qs in expansions.values() for q in qs} - {""}
        )
        evecs = dict(zip(extra, embedder.queries(extra), strict=True)) if extra else {}

    def retrieve(
        aid: str,
        base: str,
        exp: str | None,
        fill: tuple[int, int] = (0, 0),
        limit: int = MAX_CANDIDATES,
    ) -> list:
        """base：原活动名用哪种排名；exp：LLM 关键词用哪种（None = 不带扩展）；
        fill：最后再补几条原活动名的向量结果（本地, ecoinvent），只占剩下的名额。"""
        q, v = queries[aid], qvecs[aid]
        found = [local.factors[i] for i in local.rank(base, q, v, K_LOCAL)]
        found += [eco.factors[i] for i in eco.rank(base, q, v, K_ECO)]
        if exp:
            for e in expansions.get(aid, ()):
                e = clean_query(e)
                if e:
                    found += [
                        local.factors[i] for i in local.rank(exp, e, evecs[e], Q_LOCAL)
                    ]
                    found += [eco.factors[i] for i in eco.rank(exp, e, evecs[e], Q_ECO)]
        if fill[0] or fill[1]:
            found += [local.factors[i] for i in local.rank_dense(v, fill[0])]
            found += [eco.factors[i] for i in eco.rank_dense(v, fill[1])]
        seen, out = set(), []
        for f in found:
            if f.id not in seen:
                seen.add(f.id)
                out.append(f)
        return out[:limit]

    n = len(acts)
    settings = [  # (说明, base, exp, fill, limit)
        ("BM25, names only", "bm25", None, (0, 0), MAX_CANDIDATES),
        ("dense, names only", "dense", None, (0, 0), MAX_CANDIDATES),
        ("hybrid, names only", "hybrid", None, (0, 0), MAX_CANDIDATES),
    ]
    if not args.no_expand:
        settings += [
            ("BM25 + LLM keywords (= system)", "bm25", "bm25", (0, 0), MAX_CANDIDATES),
            ("dense + LLM keywords", "dense", "dense", (0, 0), MAX_CANDIDATES),
            ("hybrid + LLM keywords", "hybrid", "hybrid", (0, 0), MAX_CANDIDATES),
            ("hybrid names, BM25 keywords", "hybrid", "bm25", (0, 0), MAX_CANDIDATES),
            ("system + dense fill (max 40)", "bm25", "bm25", (4, 6), MAX_CANDIDATES),
            ("system + dense fill (max 50)", "bm25", "bm25", (4, 6), 50),
            ("system, max 50 (control)", "bm25", "bm25", (0, 0), 50),
        ]
    print(
        f"\n{n} activities; names: {K_LOCAL}+{K_ECO}, each LLM keyword: {Q_LOCAL}+{Q_ECO}"
    )
    print(f"{'setting':32s} {'recall':>15s} {'avg candidates':>15s}")
    hit: dict[str, set[str]] = {}
    for label, base, exp, fill, limit in settings:
        hit[label], total = set(), 0
        for a in acts:
            out = retrieve(a["activity_id"], base, exp, fill, limit)
            total += len(out)
            if truth[a["activity_id"]] & {identity(f.code) for f in out}:
                hit[label].add(a["activity_id"])
        k = len(hit[label])
        print(f"{label:32s} {f'{k}/{n} = {k / n:.1%}':>15s} {total / n:>15.1f}")

    b, d = hit["BM25, names only"], hit["dense, names only"]
    print(
        f"\nActivity names only: both found {len(b & d)}, only BM25 {len(b - d)}, only dense {len(d - b)}, neither {n - len(b | d)}"
    )
    if args.show_diff:
        label = {a["activity_id"]: a["activity"][:60] for a in acts}
        for title, ids in (("only BM25", b - d), ("only dense", d - b)):
            print(f"\n{title}:")
            for aid in sorted(ids):
                expert = "; ".join(names.get(c, c)[:50] for c in answers[aid])
                print(f"  {label[aid]:60s} <- {expert}")


if __name__ == "__main__":
    main()
