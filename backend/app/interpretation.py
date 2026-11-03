"""LCA 第 ④ 步 Interpretation（M6，#19）：在 LCIA 结果（app/lcia.py）上做三件事。

1. 热点：按 阶段 × 类别 汇总（Tier 1 = 4 大类，Tier 2 = 大类 + 范围），和专家 Matrix 的
   Hotspot categories sheet 同一个结构（行 = 类别，列 = 阶段）。所有格子加起来 = 总量；
   11/3 起还可以按 GHG scope（Scope 1 / 2 / 3 的各类别，app/ghg_scope.py）分行
2. 贡献分析：影响最大的 N 条 flow 和它们占总量的比例
3. 完整性：哪些 flow 没算进结果、为什么（没匹配 / 未审核 / 没有合适因子 / 缺换算…），
   以及每个指标的覆盖率——研究员据此判断结果能不能用

只看已经算出来的值，不重新计算；没有类别的 flow 归到 “Unclassified”，不会丢掉。
"""

from collections import defaultdict
from dataclasses import dataclass, field

from app.agent.classify import TIER1
from app.ghg_scope import CODES, ghg_scope, label
from app.lcia import FlowImpact, LciaResult

UNCLASSIFIED = "Unclassified"
NO_GHG_SCOPE = "No GHG scope (not classified)"
NO_STAGE = "No stage"


def tier1_of(category: str | None) -> str:
    """“Electricity (Office)” → “Electricity”；没有类别 → Unclassified。"""
    if not category:
        return UNCLASSIFIED
    name = category.split(" (")[0]
    return name if name in TIER1 else UNCLASSIFIED


@dataclass
class HotspotCell:
    stage: str
    category: str
    value: float  # 每功能单位


@dataclass
class Contributor:
    flow: FlowImpact
    stage: str
    value: float  # 每功能单位
    share: float  # 占总量的比例（0–1）


@dataclass
class Interpretation:
    code: str
    total: float  # 每功能单位
    stages: list[str]  # 列：Goal & Scope 的阶段顺序（有 flow 没阶段时最后加 No stage）
    tier1: list[str]  # 行：有值的 Tier 1 类别（按固定顺序）
    tier2: list[str]  # 行：有值的 Tier 2 类别
    tier1_cells: list[HotspotCell]
    tier2_cells: list[HotspotCell]
    ghg: list[str]  # 行：有值的 GHG scope（Scope 1、2、3 的各类别，按编号）
    ghg_cells: list[HotspotCell]
    contributors: list[Contributor]
    # 原因 → 这些 flow（只列这个指标下算不出的；同一条 flow 只出现在一个原因下）
    missing: dict[str, list[tuple[FlowImpact, str]]] = field(default_factory=dict)


def interpret(result: LciaResult, code: str, top: int = 10) -> Interpretation:
    dp = result.datapoint
    stage_names = {s.id: s.name for s in dp.stages}
    stage_order = [s.name for s in dp.stages]

    def stage_of(f: FlowImpact) -> str:
        return stage_names.get(f.activity.stage_id, NO_STAGE)

    total = next(c.per_fu for c in result.categories if c.category.code == code)
    t1: dict[tuple[str, str], float] = defaultdict(float)
    t2: dict[tuple[str, str], float] = defaultdict(float)
    tg: dict[tuple[str, str], float] = defaultdict(float)
    counted: list[tuple[FlowImpact, float]] = []
    missing: dict[str, list[tuple[FlowImpact, str]]] = defaultdict(list)
    for f in result.flows:
        stage = stage_of(f)
        value = f.impacts.get(code)
        if value is None:
            missing[f.missing[code]].append((f, stage))
            continue
        counted.append((f, value))
        t1[(stage, tier1_of(f.activity.category))] += value
        t2[(stage, f.activity.category or UNCLASSIFIED)] += value
        a = f.activity
        g = ghg_scope(a.raw_name, a.category, a.std_unit or a.unit, a.ghg_scope)
        tg[(stage, label(g.code) if g else NO_GHG_SCOPE)] += value

    used_stages = {s for s, _ in t1} | {stage_of(f) for f in result.flows}
    stages = [s for s in stage_order] + ([NO_STAGE] if NO_STAGE in used_stages else [])
    tier1_rows = [c for c in (*TIER1, UNCLASSIFIED) if any(k[1] == c for k in t1)]
    tier2_rows = sorted(
        {k[1] for k in t2},
        key=lambda c: (
            (*TIER1, UNCLASSIFIED).index(tier1_of(c) if c != UNCLASSIFIED else c),
            c,
        ),
    )

    ghg_order = [label(c) for c in CODES] + [NO_GHG_SCOPE]
    ghg_rows = [c for c in ghg_order if any(k[1] == c for k in tg)]

    def cells(d: dict[tuple[str, str], float]) -> list[HotspotCell]:
        return [HotspotCell(s, c, v) for (s, c), v in d.items()]

    counted.sort(key=lambda x: abs(x[1]), reverse=True)
    contributors = [
        Contributor(f, stage_of(f), v, v / total if total else 0.0)
        for f, v in counted[:top]
    ]
    return Interpretation(
        code=code,
        total=total,
        stages=stages,
        tier1=tier1_rows,
        tier2=tier2_rows,
        tier1_cells=cells(t1),
        tier2_cells=cells(t2),
        ghg=ghg_rows,
        ghg_cells=cells(tg),
        contributors=contributors,
        missing=dict(missing),
    )
