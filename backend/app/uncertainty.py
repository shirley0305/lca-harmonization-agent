"""不确定性分析（FR-34，11/3 新增）：结果不只给一个数，再给一个 95% 范围。

为什么需要：清单里很多数是估出来的（问卷、按金额换算），只报“828 t”会显得比实际精确。
ADVISE 有 “Uncertainty Analysis” 页但锁着；这里用已有的 DQR 分（S1）把它做出来。

做法（ecoinvent 的标准做法：pedigree matrix + Monte Carlo）：
1. 每条算进结果的 flow，影响值 = 数量 × 因子 × 分摊 / 参考流。假设它服从对数正态分布，
   中位数 = 算出来的值（ecoinvent 的惯例），离散程度 σ 由它的 5 个 DQR 分决定：
       σ² = σ²_basic + Σ σ²_dimension
   每个维度的 σ² = (ln U)² / 4，U 是 ecoinvent 数据质量指南（v3，Weidema et al. 2013，
   表 10.5；同 ecoinvent v2 的值）里的不确定性因子（= 95% 区间的几何标准差平方，所以 ln U = 2σ）。
   PACT DQR 的 5 个维度和 pedigree 一一对应：technological ↔ further technological correlation，
   temporal ↔ temporal correlation，geographical ↔ geographical correlation，completeness、reliability 同名。
   basic uncertainty 统一取 U = 1.05（ecoinvent 对大多数投入的默认值），因子库里没有每个数据集自己的值。
2. Monte Carlo：每轮每条 flow 各抽一次，加起来是这一轮的总量；跑 RUNS 轮，取 2.5% / 97.5% 分位数。
   种子固定：同样的数据每次结果一样（页面、导出、问答引用的数字一致）。
3. 每条 flow 对“范围宽度”的贡献 = 它的方差 / 所有 flow 方差之和（各 flow 独立时方差相加），
   用对数正态的方差公式直接算，不受抽样误差影响。

局限（页面上写明）：
- 只算活动数据质量带来的不确定性，因子本身的不确定性（ecoinvent 的 basic uncertainty 分布）不在因子库里
- 各 flow 当作互相独立；同一个因子用在多条 flow 上时其实是相关的，范围可能偏窄
- 没有分的维度（还没选因子等）按 3 分算，并报告条数
"""

import math
import random
from dataclasses import dataclass

from app.dqr import DIMENSIONS, Rating
from app.lcia import LciaResult

RUNS = 10_000
SEED = 2026
BINS = 24
DEFAULT_SCORE = 3  # 某个维度没有分时用的分（并报告）

# ecoinvent 数据质量指南表 10.5 的不确定性因子 U（分数 1–5）
UNCERTAINTY_FACTORS = {
    "reliability": (1.00, 1.05, 1.10, 1.20, 1.50),
    "completeness": (1.00, 1.02, 1.05, 1.10, 1.20),
    "temporal": (1.00, 1.03, 1.10, 1.20, 1.50),
    "geographical": (1.00, 1.01, 1.02, 1.02, 1.10),
    "technological": (1.00, 1.00, 1.20, 1.50, 2.00),
}
BASIC_FACTOR = 1.05


def _variance(u: float) -> float:
    """不确定性因子 U（GSD²）→ ln 空间的方差 σ²。"""
    return math.log(u) ** 2 / 4


def flow_sigma2(scores: dict[str, int | None]) -> tuple[float, int]:
    """一条 flow 的 σ²；第二个值 = 用了默认分的维度个数。"""
    s2 = _variance(BASIC_FACTOR)
    defaulted = 0
    for dim in DIMENSIONS:
        score = scores.get(dim)
        if score is None:
            score = DEFAULT_SCORE
            defaulted += 1
        s2 += _variance(UNCERTAINTY_FACTORS[dim][score - 1])
    return s2, defaulted


@dataclass
class FlowSpread:
    activity_id: int
    name: str
    value: float  # 每功能单位（算出来的值 = 中位数）
    share: float  # 占总量
    scores: dict[str, int | None]
    sigma2: float
    spread_share: float  # 对范围宽度（方差）的贡献比例
    defaulted: int  # 用了默认分的维度个数


@dataclass
class Uncertainty:
    category: str
    total: float  # 算出来的总量（每功能单位）
    low: float  # 2.5% 分位数
    median: float
    high: float  # 97.5% 分位数
    mean: float
    runs: int
    histogram: list[tuple[float, float, int]]  # (下界, 上界, 轮数)，覆盖 0.5%–99.5%
    flows: list[FlowSpread]  # 按贡献从大到小
    flows_defaulted: int  # 有维度用了默认分的 flow 条数


def _percentile(xs: list[float], p: float) -> float:
    """xs 已排序；线性插值（同 numpy 默认）。"""
    k = (len(xs) - 1) * p
    lo = math.floor(k)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def analyse(
    result: LciaResult,
    code: str,
    by_activity: dict[int, dict[str, Rating]],
    runs: int = RUNS,
) -> Uncertainty:
    total = next(c.per_fu for c in result.categories if c.category.code == code)
    flows: list[FlowSpread] = []
    for f in result.flows:
        value = f.impacts.get(code)
        if value is None or value == 0:
            continue
        scores = {d: r.score for d, r in by_activity.get(f.activity.id, {}).items()}
        s2, defaulted = flow_sigma2(scores)
        flows.append(
            FlowSpread(
                activity_id=f.activity.id,
                name=f.activity.raw_name,
                value=value,
                share=value / total if total else 0.0,
                scores={d: scores.get(d) for d in DIMENSIONS},
                sigma2=s2,
                spread_share=0.0,
                defaulted=defaulted,
            )
        )

    # 对数正态（中位数 v，ln 方差 s²）的方差 = v² · e^{s²} · (e^{s²} − 1)
    variances = [
        fl.value**2 * math.exp(fl.sigma2) * math.expm1(fl.sigma2) for fl in flows
    ]
    var_total = sum(variances)
    for fl, v in zip(flows, variances, strict=True):
        fl.spread_share = v / var_total if var_total else 0.0
    flows.sort(key=lambda fl: fl.spread_share, reverse=True)

    # 不是安全用途：只是可重复的模拟，固定种子
    rng = random.Random(SEED)  # nosec B311
    totals = [0.0] * runs
    for fl in flows:
        sigma = math.sqrt(fl.sigma2)
        for i in range(runs):
            # 影响为负（如回收抵扣）时按绝对值抽，保留符号
            totals[i] += fl.value * math.exp(rng.gauss(0.0, sigma))
    totals.sort()

    if not totals or not flows:
        return Uncertainty(code, total, total, total, total, total, runs, [], flows, 0)

    lo_edge, hi_edge = _percentile(totals, 0.005), _percentile(totals, 0.995)
    width = (hi_edge - lo_edge) / BINS or 1.0
    counts = [0] * BINS
    for t in totals:
        if lo_edge <= t <= hi_edge:
            counts[min(int((t - lo_edge) / width), BINS - 1)] += 1
    histogram = [
        (lo_edge + i * width, lo_edge + (i + 1) * width, n)
        for i, n in enumerate(counts)
    ]
    return Uncertainty(
        category=code,
        total=total,
        low=_percentile(totals, 0.025),
        median=_percentile(totals, 0.5),
        high=_percentile(totals, 0.975),
        mean=sum(totals) / runs,
        runs=runs,
        histogram=histogram,
        flows=flows,
        flows_defaulted=sum(1 for fl in flows if fl.defaulted),
    )
