"""检索：从因子库里为一条活动找出最多 40 个候选因子（因子匹配的第一段，纯代码，不调用 LLM）。

搬自 PoC（scripts/poc/evaluate.py），算法不变，只是候选从数据库读，并遵守因子库的来源开关：
- 候选池：ecoinvent 同名的多个地区版本只留一个代表（SG > RoW > GLO），SEFR 和文献因子全留
- BM25：经典的关键词相关度。一个词在这条因子名里出现、在所有因子名里又少见 → 得分高
  （类比统计里的 TF-IDF 加权）
- 本地因子的检索文本 = 名称 + reference_product：文献因子的名称常是论文标题（如 "LCA study of a delivery van"），
  靠 reference_product 补上它代表什么产品（导入时从 literature_reference_products.csv 读）
- 原活动名（加少量同义词）取 8 + 12 条；每个 LLM 检索关键词再各补 4 + 8 条；合并去重，最多 40 个。
  10/19 评估：LLM 关键词比原活动名更常带来专家的答案，所以给它们留出名额（以前原活动名先占 35 个，关键词只剩 5 个）

为什么先检索、再让 LLM 挑：因子库 2.5 万条，不可能都发给 LLM；检索把范围缩到几十条。
代价是：专家的答案如果没被检索进来，LLM 就不可能选对（PoC：召回率是 Top-3 准确率的上限）。
"""

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import EmissionFactor, FactorSource

GEO_PREF = ("SG", "RoW", "GLO")
ECOINVENT = "ecoinvent"  # factor_source.name（见 factor_import.py）
MAX_CANDIDATES = 40  # PoC：40 个时召回率 75%（加 LLM 扩展），比 60 个只少 1 个百分点

TOKEN = re.compile(r"[a-z0-9]+")
STOP = {
    "of", "for", "the", "and", "a", "to", "in", "e", "g", "only",
    "market", "production", "from", "with", "unit",
}  # fmt: skip

# 少量同义词扩展：活动里的日常说法 → 因子库里的专业说法
SYNONYMS = {
    "mrt": "train rail",
    "lrt": "train rail",
    "taxi": "car passenger",
    "commute": "transport passenger",
    "e": "",
    "waste": "treatment incineration",
    "incinerated": "incineration",
    "laptop": "computer laptop",
    "phone": "mobile smartphone",
    "monitor": "display",
    "desktop": "computer desktop",
    "electricity": "electricity grid",
    "diesel": "diesel",
    "flight": "aircraft",
    "travel": "transport",
    "water": "tap water potable",
    # 清洁用化学品：ecoinvent 有专门的 "cleaning consumables" 数据集，专家也用它代表这一类
    "detergent": "cleaning consumables",
    "soap": "cleaning consumables",
    "handsoap": "cleaning consumables",
    "bleach": "cleaning consumables",
    "wax": "cleaning consumables",
    "sanitizer": "cleaning consumables",
    "sanitiser": "cleaning consumables",
    "disinfectant": "cleaning consumables",
}

# LLM 关键词里常带的泛泛之词：几乎每条因子名都可能有，只会把检索拉偏，去掉
QUERY_NOISE = {
    "per", "kilogram", "kg", "tonne", "kilometre", "km", "person", "manufacturing",
    "use", "operation", "waste", "treatment", "singapore",
}  # fmt: skip


def tokens(text: str) -> list[str]:
    out = []
    for t in TOKEN.findall(str(text).lower()):
        if t in STOP:
            continue
        out.append(
            t[:-1] if len(t) > 3 and t.endswith("s") else t
        )  # 极简词干：去掉复数 s
    return out


def clean_query(query: str) -> str:
    """LLM 关键词去掉泛泛之词；关键词本身就是讲废弃物的（如 "waste incineration"）时保留 waste / treatment。"""
    words = tokens(query)
    keep_waste = any(w in ("incineration", "landfill", "recycling") for w in words)
    noise = QUERY_NOISE - {"waste", "treatment"} if keep_waste else QUERY_NOISE
    return " ".join(w for w in words if w not in noise)


def with_synonyms(query: str) -> str:
    extra = " ".join(SYNONYMS.get(w, "") for w in tokens(query))
    return f"{query} {extra}"


class BM25:
    def __init__(self, docs: list[str], k1: float = 1.5, b: float = 0.75):
        self.docs = [Counter(tokens(d)) for d in docs]
        self.lengths = [sum(d.values()) for d in self.docs]
        self.avg = sum(self.lengths) / max(1, len(self.docs))
        df = Counter(t for d in self.docs for t in d)
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}
        self.k1, self.b = k1, b

    def top(self, query: str, k: int) -> list[int]:
        q = set(tokens(query))
        scores = []
        for i, tf in enumerate(self.docs):
            s = 0.0
            for t in q:
                if t in tf:
                    norm = 1 - self.b + self.b * self.lengths[i] / self.avg
                    s += self.idf[t] * tf[t] * (self.k1 + 1) / (tf[t] + self.k1 * norm)
            if s > 0:
                scores.append((s, i))
        scores.sort(reverse=True)
        return [i for _, i in scores[:k]]


@dataclass(frozen=True)
class Candidate:
    id: int  # emission_factor.id
    code: str  # 如 E00001 / S0299 / L001
    name: str
    unit: str
    geography: str | None
    source: str  # ecoinvent / SEFR / Literature / expert-derived
    reference_product: str | None = None


class FactorIndex:
    """因子库的检索索引：分 ecoinvent 和本地（SEFR + 文献）两个 BM25，各取各的名额。"""

    def __init__(self, factors: list[Candidate]):
        by_name: dict[str, list[Candidate]] = defaultdict(list)
        self.local: list[Candidate] = []
        for f in factors:
            if f.source == ECOINVENT:
                by_name[f.name].append(f)
            else:
                self.local.append(f)
        self.eco = [min(fs, key=_geo_rank) for fs in by_name.values()]
        self._bm_eco = BM25([f.name for f in self.eco])
        self._bm_local = BM25(
            [f"{f.name} {f.reference_product or ''}" for f in self.local]
        )

    def search(
        self,
        activity: str,
        unit: str | None = None,
        extra_queries: list[str] | tuple[str, ...] = (),
        k_local: int = 8,
        k_eco: int = 12,
        q_local: int = 4,
        q_eco: int = 8,
        limit: int = MAX_CANDIDATES,
    ) -> list[Candidate]:
        base = with_synonyms(f"{activity} {unit or ''}")
        found = [self.local[i] for i in self._bm_local.top(base, k_local)]
        found += [self.eco[i] for i in self._bm_eco.top(base, k_eco)]
        for q in extra_queries:  # LLM 生成的检索关键词，每个再补几条
            q = clean_query(q)
            found += [self.local[i] for i in self._bm_local.top(q, q_local)]
            found += [self.eco[i] for i in self._bm_eco.top(q, q_eco)]
        seen: set[int] = set()
        out = []
        for f in found:
            if f.id not in seen:
                seen.add(f.id)
                out.append(f)
        return out[:limit]


def _geo_rank(f: Candidate) -> int:
    return GEO_PREF.index(f.geography) if f.geography in GEO_PREF else len(GEO_PREF)


def load_candidates(session: Session) -> list[Candidate]:
    rows = session.execute(
        select(
            EmissionFactor.id,
            EmissionFactor.code,
            EmissionFactor.name,
            EmissionFactor.unit,
            EmissionFactor.geography,
            FactorSource.name,
            EmissionFactor.reference_product,
        )
        .join(FactorSource)
        .order_by(EmissionFactor.id)
    )
    return [Candidate(*row) for row in rows]


_cache: dict[str, object] = {}


def factor_index(session: Session) -> FactorIndex:
    """建一次索引约 1 秒（2.5 万条），所以缓存起来。

    缓存的“钥匙” = 数据库地址 + 因子数量 + 最大编号：因子库重新导入、或换了一个数据库，钥匙就变，索引重建。
    """
    count, max_id = session.execute(
        select(func.count(), func.max(EmissionFactor.id)).select_from(EmissionFactor)
    ).one()
    key = (str(session.get_bind().url), count, max_id)
    if _cache.get("key") != key:
        _cache["index"] = FactorIndex(load_candidates(session))
        _cache["key"] = key
    return _cache["index"]  # type: ignore[return-value]
