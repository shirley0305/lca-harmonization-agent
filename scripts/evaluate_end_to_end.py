"""端到端核对（NFR-15，#20）：用专家自己选的因子跑一遍系统，结果和专家 Matrix 的 Hotspot sheet 比。

为什么要做：前面各步都单独测过（抽取、单位、计算、热点），但“整条链算出来的数和专家一样吗”
只有拿真实合同跑一遍才知道。因子用专家自己选的 → 差异只来自系统的抽取、单位换算、计算、汇总，
不混入 Agent 选因子的误差（那个由 scripts/evaluate_matching.py 单独评估）。

用法（专家数据只在本地，见下面“数据去哪了”）：
  uv run scripts/evaluate_end_to_end.py                        # 资料/导师Matrix全集 里所有带 Hotspot sheet 的 Matrix
  uv run scripts/evaluate_end_to_end.py "<某个 Matrix>.xlsx"    # 只跑一个文件
  uv run scripts/evaluate_end_to_end.py --categories system    # 类别用系统的 LLM 分类（.env 的 LLM），不用专家的

每个文件的做法（都走系统的正式代码，不另写一套计算）：
1. 临时 SQLite 数据库（用完删除）：导入因子库（factors.csv，只要 GWP100）
2. extract_matrix → import_matrix（阶段采用文件的）；Goal & Scope：参考流 = 文件 Conversion 系数，指标 = GWP100
3. 类别：默认用专家 Hotspot sheet 标的类别（只核对计算）；--categories system 用系统分类（再加上分类误差）
4. 因子：每条活动按名字在 EF sheet 找专家选的因子，在系统因子库里找同名、数值最接近的那条，标为已接受。
   活动和因子单位不同、系统又不能按定义换算时，照专家的做法（原数量直接乘因子）记一条换算，报告里列出
5. calculate（M4）+ interpret（M6）→ 比：
   - 每功能单位 GWP 总量 vs 专家的矩阵结果（ISO 表 “Matrix G = B*s” 的 GWP100 行之和），目标 1% 以内
   - 阶段 × Tier 1 / Tier 2 vs Hotspot sheet 上半部分
   - 每条 flow 每个阶段 vs Hotspot sheet 下半部分（Hotspot sheet 没填的文件，按 flow 和 Matrix G 比）
6. 每条差异按原因分类（见 CAUSES）

数据去哪了：只读 资料/ 里的原始 Matrix；报告写到 data/private/e2e/（整个 data/private/ 不进 Git）；
临时数据库在系统临时目录里，跑完就删，不碰 data/app.db。
"""

import argparse
import csv
import re
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.classify import SCOPE_LABELS, TIER1
from app.api.mappings import activity_unit
from app.db import Base, make_engine
from app.factor_import import GWP100, import_factors
from app.interpretation import UNCLASSIFIED, interpret, tier1_of
from app.inventory_import import import_matrix
from app.lcia import calculate
from app.matrix_extract import ISO_MATRIX, extract_matrix
from app.models import (
    Datapoint,
    EfMapping,
    EmissionFactor,
    FactorImpact,
    ImpactCategory,
    MappingStatus,
    Project,
    UnitConversion,
)
from app.units import definition_factor

GWP = GWP100["code"]
TOTAL_TOLERANCE = 0.01  # Issue #20：每功能单位总量和专家相差 1% 以内
CELL_TOLERANCE = 0.01  # 单条 flow / 单个热点格子：相对差超过 1% 才列出
NOISE = 1e-6  # 比专家总量的百万分之一还小的差异不列（浮点误差、可忽略的小 flow）
ROW_REF = re.compile(
    r"!\$?[A-Z]+\$?(\d+)\s*$"
)  # Hotspot C 列的公式，如 ='Matrix (L5) ISO'!A8
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-")
ASSUMED_CONVERSION = (
    "End-to-end check (NFR-15): the expert Matrix multiplies the amount in its "
    "original unit by the factor directly, so the check does the same."
)

# 差异原因（报告里的说明）
CAUSES = {
    "sign": "The expert matrix counts this flow as negative (a sign error in the file); the system counts it as positive",
    "not_imported": "The expert sheet has this flow, but the system did not import it",
    "not_in_expert": "The system imported this flow, but the expert hotspot sheet has no value for it",
    "no_expert_factor": "The expert gave no factor for this flow",
    "factor_not_in_library": "The expert's factor is not in the system's factor library",
    "not_counted": "The system did not count this flow",
    "quantity": "The quantity differs from the expert's activity data",
    "factor_value": "The library value of the factor differs from the value the expert used",
    "unit_conversion": "The system converts the unit (import standardisation or unit definition); the expert multiplied the original amount directly",
    "unexplained": "Same quantity, factor and unit: cause not found automatically",
}


def norm(v) -> str:
    return re.sub(r"\s+", " ", str(v)).strip().lower() if v is not None else ""


def num(v) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, int | float):
        return float(v)
    try:
        return float(str(v).replace(",", ""))
    except ValueError:
        return None


def rel_diff(system: float, expert: float) -> float:
    """相对差（系统 − 专家）/ 专家；专家为 0 时：系统也为 0 → 0，否则无穷大。"""
    if expert == 0:
        return 0.0 if system == 0 else float("inf")
    return (system - expert) / abs(expert)


def system_category(tier2: str) -> str:
    """专家的 Tier 2（如 “Waste (Security related)”）→ 系统的写法（“Waste (Service related)”）。"""
    tier1 = tier1_of(tier2)
    if tier1 == UNCLASSIFIED:
        return UNCLASSIFIED
    low = tier2.lower()
    if low.endswith("(office)"):
        scope = "office"
    elif low.endswith("(employee commute)"):
        scope = "commute"
    else:  # (Security related) / (Cleaning related)
        scope = "service"
    return f"{tier1} ({SCOPE_LABELS[scope]})"


# ---------------------------------------------------------------- 读专家的 Matrix


@dataclass
class ExpertFactor:
    """EF sheet 的一行：专家给这个 flow 选的因子。"""

    activity: str
    unit: str
    kind: str  # "ecoinvent" / "sefr/literature" / ""（没给因子）
    name: str  # 因子名（SEFR 去掉 “SEFR - ” 前缀；ecoinvent 用 ecoinvent 活动名）
    value: (
        float | None
    )  # 专家 Matrix 实际用的值：GWP100: total (SEFR+ecoinvent+litdata)
    lookup_value: (
        float | None
    )  # 在因子库里挑同名因子用的值（SEFR/文献 = EF Data；ecoinvent = PCF excl.）
    iso_row: int | None = (
        None  # 对应 ISO 表的哪一行（按顺序和名字对上，见 align_names）
    )


@dataclass
class ExpertFlow:
    """Hotspot sheet 第 37 行起的一行：一个 flow 在各阶段的排放（每功能单位）。"""

    iso_row: int | None  # 指向 ISO 表的行号（C 列公式）；C 列直接写活动名的文件为 None
    name: str | None
    tier1: str
    tier2: str
    values: list[float]  # 每个阶段的 kg CO2-eq / 功能单位
    amounts: list[float]  # 每个阶段的活动数据（ISO 表里的原值，输入为负）


@dataclass
class ExpertResult:
    stages: list[str]
    total: float  # 每功能单位：Hotspot sheet 的合计
    tier1: dict[tuple[str, int], float]  # (Tier 1, 阶段序号) → 值
    tier2: dict[tuple[str, int], float]  # (系统写法的 Tier 2, 阶段序号) → 值
    flows: list[ExpertFlow]
    factors: list[ExpertFactor]
    # 专家的矩阵结果（ISO 表 Matrix G 的 GWP100 行）：ISO 行号 → 这个 flow 所有阶段合计（每功能单位）
    matrix_flows: dict[int, float] = field(default_factory=dict)
    matrix_total: float | None = None

    @property
    def hotspot_filled(self) -> bool:
        return any(self.tier1.values()) or any(any(f.values) for f in self.flows)

    @property
    def reference_total(self) -> float:
        """和系统比的专家总量：矩阵结果优先（Issue #20 ②），没有时用 Hotspot 合计。"""
        return self.matrix_total if self.matrix_total is not None else self.total


def read_matrix_g(rows: list[list]) -> tuple[dict[int, float], list[tuple[int, str]]]:
    """ISO 表：Matrix G 的 GWP100 行（每个 I/O 列 = 一个 flow 的排放，每功能单位），
    以及清单区域每一行的 (行号, 名字)（给 Hotspot sheet 只写名字的文件对行号用）。

    I/O 列的顺序和 flow 行的顺序一样（每个输入 / 输出 flow 有自己的一列），按名字依次对上行号。
    """
    h = next(i for i, r in enumerate(rows[:10]) if r and norm(r[0]) == "matrix a")
    header = rows[h]
    conv = next(j for j, v in enumerate(header) if norm(v) == "conversion")
    names: list[tuple[int, str]] = []
    for i in range(h + 1, len(rows)):
        first = norm(rows[i][0] if rows[i] else None)
        if first.startswith(("scaling factor", "matrix b")):
            break
        if first:
            names.append((i + 1, first))  # Excel 行号从 1 开始
    g = next(
        (i for i, r in enumerate(rows) if r and norm(r[0]).startswith("matrix g")), None
    )
    gwp_row = (
        next(
            (
                rows[i]
                for i in range(g + 1, min(g + 15, len(rows)))
                if rows[i] and norm(rows[i][0]).startswith("gwp100: total")
            ),
            None,
        )
        if g is not None
        else None
    )
    if gwp_row is None:
        return {}, names
    result, pointer = {}, 0
    for j in range(conv + 1, len(header)):
        name = norm(header[j])
        if not name:
            continue
        k = next((k for k in range(pointer, len(names)) if names[k][1] == name), None)
        if k is None:
            continue
        pointer = k + 1
        result[names[k][0]] = num(gwp_row[j] if j < len(gwp_row) else None) or 0.0
    return result, names


def align_names(items: list, names: list[tuple[int, str]], name_of) -> None:
    """只有活动名、没有 ISO 行号的行（EF sheet；Hotspot sheet 只写名字的文件）：
    两边顺序一样，按名字依次对上行号。同名的 flow（如两条 “Transportation (to waste
    treatment facilities)”）靠顺序区分。
    """
    pointer = 0
    for f in items:
        if f.iso_row is not None or not name_of(f):
            continue
        k = next(
            (k for k in range(pointer, len(names)) if names[k][1] == norm(name_of(f))),
            None,
        )
        if k is not None:
            f.iso_row = names[k][0]
            pointer = k + 1


def read_ef_sheet(rows: list[list]) -> list[ExpertFactor]:
    """EF sheet：按表头文字找列（和 scripts/extract_expert_mappings.py 同样的规则）。"""
    h = next(i for i, r in enumerate(rows[:20]) if r and norm(r[0]) == "activity")
    hdr = [norm(v) for v in rows[h]]

    def col(pred):
        return next((j for j, v in enumerate(hdr) if pred(v)), None)

    c_unit = col(lambda v: v.startswith("unit from activity"))
    c_name = col(lambda v: v == "name")
    c_val = col(lambda v: v == "ef data")
    c_type = col(lambda v: v.startswith("type of ef"))
    c_pcf = col(lambda v: v.startswith("pcf excluding biogenic"))
    c_total = col(lambda v: v.startswith("gwp100: total"))
    # ecoinvent 名称：表头上方标着 “EF name”；找不到就找 UUID 那一列的下一列
    c_eco = next(
        (j for r in rows[:h] for j, v in enumerate(r) if norm(v) == "ef name"), None
    )
    if c_eco is None:
        for r in rows[h + 1 : h + 60]:
            j = next(
                (j for j, v in enumerate(r) if isinstance(v, str) and UUID.match(v)),
                None,
            )
            if j is not None:
                c_eco = j + 1
                break

    out, blank = [], 0
    for r in rows[h + 1 :]:

        def g(c, r=r):
            return r[c] if c is not None and c < len(r) else None

        act = g(0)
        if act in (None, "") or norm(act) == "0":
            blank += 1
            if blank >= 3:  # 连续 3 行空 = 表结束
                break
            continue
        blank = 0
        kind = norm(g(c_type))
        eco = kind == "ecoinvent"
        name = str((g(c_eco) if eco else g(c_name)) or "").strip()
        if not eco:
            name = re.sub(r"^SEFR\s*-\s*", "", name, flags=re.IGNORECASE).strip()
        out.append(
            ExpertFactor(
                activity=str(act).strip(),
                unit=str(g(c_unit) or "").strip(),
                kind=kind if kind in ("ecoinvent", "sefr/literature") else "",
                name=name,
                value=num(g(c_total)),
                lookup_value=num(g(c_pcf) if eco else g(c_val)),
            )
        )
    return out


def parse_hotspot(
    values: list[list], refs: list, factors: list[ExpertFactor]
) -> ExpertResult:
    """Hotspot categories sheet。values = 值；refs = 同一张表 C 列的公式（找 ISO 行号用）。

    上半部分：表头行（阶段名 … Total）、TIER 1 四行、TIER 2 若干行、合计行（第 1 列空）；
    右边几列是乘了 weightage factor 的另一套，不读。下半部分（“Tier 1 | Tier 2 | Tier 3” 表头之后）
    每行一个 flow：Tier 1、Tier 2、ISO 行、各阶段排放、合计、空一列、各阶段活动数据。
    """
    h = next(
        i for i, r in enumerate(values[:15]) if any(norm(v) == "total" for v in r[:15])
    )
    tcol = next(j for j, v in enumerate(values[h]) if norm(v) == "total")
    stages = [str(v).strip() for v in values[h][1:tcol]]
    n = len(stages)

    tier1: dict[tuple[str, int], float] = {}
    tier2: dict[tuple[str, int], float] = defaultdict(float)
    total, section = None, 0
    for r in values[h + 1 : h + 30]:
        first = norm(r[0] if r else None)
        if first.startswith("tier 1"):
            section = 1
            continue
        if first.startswith("tier 2"):
            section = 2
            continue
        if first.startswith("tier 3"):
            break
        label = str(r[0]).strip() if r and r[0] else None
        cells = [num(v) or 0.0 for v in r[1:tcol]]
        if label and section == 1 and label in TIER1:
            tier1.update({(label, i): v for i, v in enumerate(cells)})
        elif label and section == 2 and tier1_of(label) != UNCLASSIFIED:
            for i, v in enumerate(cells):  # 两个 Tier 2 可能对应系统的同一个写法
                tier2[(system_category(label), i)] += v
        elif label is None and section == 2 and total is None:
            total = num(r[tcol] if len(r) > tcol else None)
    if total is None:  # 没有合计行：用 Tier 2 各格加起来
        total = sum(tier2.values())

    start = next(
        i
        for i, r in enumerate(values)
        if i > h
        and len(r) > 2
        and [norm(v) for v in r[:3]] == ["tier 1", "tier 2", "tier 3"]
    )
    flows = []
    for i in range(start + 1, len(values)):
        r = values[i]
        if not (r and isinstance(r[0], str) and r[0].strip() in TIER1):
            break  # 表下面还有别的汇总表，不读
        ref = refs[i] if i < len(refs) else None
        ref = getattr(ref, "text", ref)  # 数组公式对象 → 公式文字
        m = ROW_REF.search(str(ref or ""))
        # 没有单格引用（直接写名字，或 ='…ISO'!A8:A80 这种数组公式）：用 C 列显示的活动名
        name = str(r[2]).strip() if r[2] not in (None, "") else None
        cells = [num(v) or 0.0 for v in r[3 : 3 + n]]
        amounts = [num(v) or 0.0 for v in r[3 + n + 2 : 3 + 2 * n + 2]]
        flows.append(
            ExpertFlow(
                iso_row=int(m.group(1)) if m else None,
                name=name,
                tier1=r[0].strip(),
                tier2=str(r[1] or "").strip(),
                values=cells,
                amounts=amounts + [0.0] * (n - len(amounts)),
            )
        )
    return ExpertResult(stages, total, tier1, dict(tier2), flows, factors)


def read_expert(path: Path) -> ExpertResult | None:
    """读专家的结果；没有 Hotspot sheet（专业服务的 Matrix）返回 None。"""
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        sheets = [s for s in wb.sheetnames if "hotspot" in s.lower()]
        if not sheets or "EF" not in wb.sheetnames:
            return None
        values = [list(r) for r in wb[sheets[0]].iter_rows(values_only=True)]
        ef_rows = [list(r) for r in wb["EF"].iter_rows(values_only=True)]
        iso = next(s for s in wb.sheetnames if s.strip().endswith("ISO"))
        iso_rows = [list(r) for r in wb[iso].iter_rows(values_only=True)]
    finally:
        wb.close()
    wb = load_workbook(path, read_only=True)  # 第二次读要公式（C 列指向 ISO 哪一行）
    try:
        refs = [
            r[2] if len(r) > 2 else None
            for r in wb[sheets[0]].iter_rows(max_col=3, values_only=True)
        ]
    finally:
        wb.close()
    expert = parse_hotspot(values, refs, read_ef_sheet(ef_rows))
    expert.matrix_flows, names = read_matrix_g(iso_rows)
    if expert.matrix_flows:
        expert.matrix_total = sum(expert.matrix_flows.values())
    align_names(expert.flows, names, lambda f: f.name)
    align_names(expert.factors, names, lambda f: f.activity)
    return expert


# ---------------------------------------------------------------- 在系统里跑一遍


@dataclass
class LibraryFactor:
    id: int
    name: str
    unit: str
    value: float | None  # GWP100


def factor_index(session: Session) -> dict[str, list[LibraryFactor]]:
    """因子库：名字（小写）→ 同名的所有因子（ecoinvent 同名有几十个地区版本）。"""
    rows = session.execute(
        select(
            EmissionFactor.id,
            EmissionFactor.name,
            EmissionFactor.unit,
            FactorImpact.value,
        )
        .outerjoin(FactorImpact, FactorImpact.factor_id == EmissionFactor.id)
        .outerjoin(ImpactCategory, ImpactCategory.id == FactorImpact.impact_category_id)
        .where((ImpactCategory.code == GWP) | (ImpactCategory.code.is_(None)))
    )
    index: dict[str, list[LibraryFactor]] = defaultdict(list)
    for fid, name, unit, value in rows:
        index[norm(name)].append(LibraryFactor(fid, name, unit, value))
    return index


def resolve(
    ef: ExpertFactor, index: dict[str, list[LibraryFactor]]
) -> LibraryFactor | None:
    """专家的因子 → 系统因子库里同名、数值最接近的那条（同名的地区 / 年份版本里挑）。"""
    candidates = index.get(norm(ef.name)) if ef.kind else None
    if not candidates:
        return None
    target = ef.lookup_value if ef.lookup_value is not None else ef.value
    if target is None:
        return candidates[0]
    return min(
        candidates,
        key=lambda c: abs(c.value - target) if c.value is not None else float("inf"),
    )


@dataclass
class FlowRow:
    """一条 flow 在一个阶段：专家的值 vs 系统的值。"""

    stage: str
    name: str
    iso_row: int | None
    expert: float
    system: float | None
    expert_amount: float | None
    system_amount: float | None
    unit: str | None
    expert_factor: str = ""
    expert_value: float | None = None  # 专家用的因子值
    library_value: float | None = None  # 系统因子库里的值
    conversion: float | None = None
    factor_unit: str | None = None
    # 1 个原单位 = ? 个因子单位（导入标准化 × 审核页换算）；专家 Matrix 里永远是 1
    scale: float | None = None
    cause: str | None = None  # 差异原因；None = 一致（或差异可忽略）
    detail: str = ""


@dataclass
class FileReport:
    file: str
    stages: list[str]
    expert_total: float
    system_total: float
    coverage: str
    tier1: list[tuple[str, int, float, float]]  # (类别, 阶段序号, 专家, 系统)
    tier2: list[tuple[str, int, float, float]]
    flows: list[FlowRow]
    hotspot_compared: bool = True
    notes: list[str] = field(default_factory=list)

    @property
    def diff(self) -> float:
        return rel_diff(self.system_total, self.expert_total)

    @property
    def sign_corrected_total(self) -> float:
        """专家总量里把符号写反的 flow 改成正数后（系统的做法）：专家减掉的 |x| 加回两倍。"""
        return self.expert_total + sum(
            2 * abs(f.expert) for f in self.flows if f.cause == "sign" and f.expert < 0
        )

    @property
    def passed(self) -> bool:
        return abs(self.diff) <= TOTAL_TOLERANCE

    @property
    def differences(self) -> list[FlowRow]:
        return [f for f in self.flows if f.cause]


def run_in_system(
    session: Session,
    path: Path,
    expert: ExpertResult,
    index: dict[str, list[LibraryFactor]],
    gwp: ImpactCategory,
    llm=None,
) -> FileReport:
    """把一个 Matrix 走一遍系统：导入 → 专家因子标为已接受 → 计算 → 解读 → 和专家比。"""
    extraction = extract_matrix(path.read_bytes())
    if extraction.layout != ISO_MATRIX or extraction.reference_flow is None:
        raise ValueError("not an ISO matrix with a reference flow")
    ref = extraction.reference_flow
    project = Project(name="NFR-15 end-to-end check")
    dp = Datapoint(
        project=project,
        name=path.stem,
        reference_amount=ref.conversion_factor,
        reference_unit=ref.unit,
        functional_unit=ref.unit,
    )
    dp.impact_categories = [gwp]
    session.add(dp)
    session.flush()
    summary = import_matrix(session, dp, path.name, extraction)
    notes = list(summary.warnings)
    session.refresh(dp)
    activities = list(dp.activities)

    # ---- 专家的 flow：按 ISO 行号对上系统的活动（只写名字的文件已在 read_expert 里对好行号）----
    by_row = {f.iso_row: f for f in expert.flows if f.iso_row is not None}

    # ---- 类别 ----
    if llm is None:
        for a in activities:
            ef = by_row.get(a.source_row)
            a.category = system_category(ef.tier2) if ef else None
    else:
        from app.agent.graph import run_classification

        run_classification(session, dp.id, llm)
        wrong = sum(
            1
            for a in activities
            if (ef := by_row.get(a.source_row))
            and a.category != system_category(ef.tier2)
        )
        notes.append(
            f"Categories from the system's classifier: {wrong} of {len(activities)} "
            "activities differ from the expert's hotspot categories."
        )

    # ---- 因子：专家选的那条，标为已接受 ----
    factors_by_row = {f.iso_row: f for f in expert.factors if f.iso_row is not None}
    factors_by_key: dict[tuple[str, str], ExpertFactor] = {}
    factors_by_name: dict[str, ExpertFactor] = {}
    for f in expert.factors:
        factors_by_key.setdefault((norm(f.activity), norm(f.unit)), f)
        factors_by_name.setdefault(norm(f.activity), f)
    chosen: dict[int, tuple[ExpertFactor | None, LibraryFactor | None]] = {}
    assumed: list[str] = []
    now = datetime.now(UTC)
    for a in activities:
        ef = (
            factors_by_row.get(a.source_row)
            or factors_by_key.get((norm(a.raw_name), norm(a.unit)))
            or factors_by_name.get(norm(a.raw_name))
        )
        lib = resolve(ef, index) if ef else None
        chosen[a.id] = (ef, lib)
        if lib is None:
            continue
        mapping = EfMapping(
            activity_id=a.id,
            chosen_factor_id=lib.id,
            status=MappingStatus.APPROVED,
            reviewed_at=now,
        )
        std_quantity, unit = activity_unit(a)
        if unit and unit != lib.unit and definition_factor(unit, lib.unit) is None:
            # 研究员在审核页会填一个系数；这里照专家：原数量直接乘因子 → 系数 = 原数量 / 标准数量
            undo = a.quantity / std_quantity if a.quantity and std_quantity else 1.0
            assumed.append(f"{a.raw_name} ({a.unit} → factor in {lib.unit})")
            uc = UnitConversion(
                from_unit=unit,
                to_unit=lib.unit,
                factor=undo,
                source_or_assumption=ASSUMED_CONVERSION,
            )
            session.add(uc)
            session.flush()
            mapping.unit_conversion_id = uc.id
        session.add(mapping)
    session.flush()
    session.expire_all()  # 让计算读到刚写的映射
    unmapped = [a.raw_name for a in activities if chosen[a.id][1] is None]
    if unmapped:
        no_factor = [
            a.raw_name
            for a in activities
            if chosen[a.id][1] is None
            and not (chosen[a.id][0] and chosen[a.id][0].kind)
        ]
        notes.append(
            "Not mapped (counted as 0 on both sides when the expert gave no factor): "
            + "; ".join(
                f"{n} ({'expert gave no factor' if n in no_factor else 'factor not in library'})"
                for n in dict.fromkeys(unmapped)
            )
        )
    if assumed:
        notes.append(
            "Unit differs from the factor and the system cannot convert it by definition "
            "(a researcher would enter a factor on the review page); the check multiplies the "
            "original amount directly, as the expert did: "
            + "; ".join(dict.fromkeys(assumed))
        )

    # ---- 计算 + 解读（系统的正式代码）----
    result = calculate(session, dp)
    interp = interpret(result, GWP)
    total = result.categories[0]
    coverage = f"{total.coverage.with_value}/{total.coverage.flows} flows counted" + (
        " ("
        + ", ".join(f"{k} {v}" for k, v in sorted(total.coverage.missing.items()))
        + ")"
        if total.coverage.missing
        else ""
    )
    notes += result.warnings

    # ---- 阶段对应：按位置（两边都按 ISO 表的阶段顺序）；数量不同时按名字 ----
    sys_stages = [s.name for s in dp.stages]
    if len(sys_stages) == len(expert.stages):
        stage_index = {name: i for i, name in enumerate(sys_stages)}
    else:
        lookup = {norm(s): i for i, s in enumerate(expert.stages)}
        stage_index = {s: lookup[norm(s)] for s in sys_stages if norm(s) in lookup}
        notes.append(
            f"Stage count differs (system {len(sys_stages)}, expert {len(expert.stages)}); "
            "stages matched by name."
        )
    stage_of = {s.id: s.name for s in dp.stages}

    # ---- 热点格子 ----
    def grid(cells, expert_cells) -> list[tuple[str, int, float, float]]:
        system: dict[tuple[str, int], float] = defaultdict(float)
        for c in cells:
            if c.stage in stage_index:
                system[(c.category, stage_index[c.stage])] += c.value
        keys = sorted(
            set(system) | {k for k, v in expert_cells.items() if v},
            key=lambda k: (k[0], k[1]),
        )
        return [
            (k[0], k[1], expert_cells.get(k, 0.0), system.get(k, 0.0)) for k in keys
        ]

    tier1 = grid(interp.tier1_cells, expert.tier1)
    tier2 = grid(interp.tier2_cells, expert.tier2)

    # ---- 每条 flow ----
    # Hotspot sheet 填了：每条 flow 每个阶段比；没填：每条 flow（所有阶段合计）和 Matrix G 比
    per_stage = expert.hotspot_filled
    system_flows: dict[tuple[int | None, int | None], list] = defaultdict(list)
    for f in result.flows:
        i = (
            stage_index.get(stage_of.get(f.activity.stage_id, ""))
            if per_stage
            else None
        )
        system_flows[(f.activity.source_row, i)].append(f)
    rows: list[FlowRow] = []
    for (iso_row, i), group in system_flows.items():
        f = group[0]
        a = f.activity
        ef, lib = chosen[a.id]
        efl = by_row.get(iso_row)
        values = [g.impacts.get(GWP) for g in group]
        system = (
            None if all(v is None for v in values) else sum(v or 0.0 for v in values)
        )
        if per_stage:
            expert_value = efl.values[i] if efl and i is not None else 0.0
            expert_amount = abs(efl.amounts[i]) if efl and i is not None else None
            system_amount = a.quantity
            stage = stage_of.get(a.stage_id, "No stage")
        else:
            expert_value = expert.matrix_flows.get(iso_row, 0.0)
            expert_amount = system_amount = None  # Matrix G 是各阶段合计，不比数量
            stage = "All stages"
        row = FlowRow(
            stage=stage,
            name=a.raw_name,
            iso_row=iso_row,
            expert=expert_value,
            system=system,
            expert_amount=expert_amount,
            system_amount=system_amount,
            unit=a.unit,
            expert_factor=ef.name if ef else "",
            expert_value=ef.value if ef else None,
            library_value=lib.value if lib else None,
            conversion=f.conversion_factor,
            factor_unit=f.factor.unit if f.factor else None,
            scale=(
                (a.std_quantity / a.quantity if a.std_unit and a.quantity else 1.0)
                * f.conversion_factor
                if f.conversion_factor is not None
                else None
            ),
        )
        known = efl is not None or (not per_stage and iso_row in expert.matrix_flows)
        row.cause, row.detail = explain(
            row, ef, lib, known, f.missing.get(GWP), expert.reference_total
        )
        if (
            row.cause == "sign"
        ):  # 符号错在哪：阶段列（导入时会警告）还是这个 flow 自己的 I/O 列
            row.detail = (
                "stage column, flagged at import"
                if any(w.startswith(f"Row {iso_row} ") for w in summary.warnings)
                else "in the flow's own I/O column (+1 for an output); not checked at import"
            )
        rows.append(row)
    if per_stage:  # 专家有、系统没导入的
        for efl in expert.flows:
            for i, value in enumerate(efl.values):
                if not value or (efl.iso_row, i) in system_flows:
                    continue
                row = FlowRow(
                    stage=expert.stages[i],
                    name=efl.name or f"ISO row {efl.iso_row}",
                    iso_row=efl.iso_row,
                    expert=value,
                    system=None,
                    expert_amount=abs(efl.amounts[i]),
                    system_amount=None,
                    unit=None,
                )
                if significant(0.0, value, expert.reference_total):
                    row.cause = "not_imported"
                rows.append(row)
    else:
        imported = {k[0] for k in system_flows}
        for iso_row, value in expert.matrix_flows.items():
            if value and iso_row not in imported:
                row = FlowRow(
                    "All stages",
                    f"ISO row {iso_row}",
                    iso_row,
                    value,
                    None,
                    None,
                    None,
                    None,
                )
                if significant(0.0, value, expert.reference_total):
                    row.cause = "not_imported"
                rows.append(row)
    if not per_stage:
        notes.append(
            "The expert's hotspot sheet is not filled in (all zero); stage x category cells "
            "cannot be compared, and flows are compared with the matrix result (all stages)."
        )
    elif expert.matrix_total is not None and significant(
        expert.total, expert.matrix_total, expert.matrix_total
    ):
        notes.append(
            f"The expert's hotspot total ({expert.total:.6g}) differs from the expert's matrix "
            f"result ({expert.matrix_total:.6g})."
        )

    return FileReport(
        file=path.name,
        stages=expert.stages,
        expert_total=expert.reference_total,
        hotspot_compared=per_stage,
        system_total=total.per_fu,
        coverage=coverage,
        tier1=tier1,
        tier2=tier2,
        flows=rows,
        notes=notes,
    )


def significant(system: float, expert: float, expert_total: float) -> bool:
    diff = abs(system - expert)
    return diff > CELL_TOLERANCE * abs(expert) and diff > NOISE * abs(expert_total)


def explain(
    row: FlowRow,
    ef: ExpertFactor | None,
    lib: LibraryFactor | None,
    known: bool,
    missing: str | None,
    expert_total: float,
) -> tuple[str | None, str]:
    """这条 flow 有没有明显差异；有的话最可能的原因（按先后顺序检查）。"""
    system = row.system or 0.0
    if not significant(system, row.expert, expert_total):
        return None, ""
    if not known:
        return "not_in_expert", ""
    if row.expert < 0 < system and not significant(system, -row.expert, expert_total):
        return "sign", ""
    if row.system is None:
        if ef is None or not ef.kind:
            return "no_expert_factor", ""
        if lib is None:
            return "factor_not_in_library", f"'{ef.name}'"
        return "not_counted", missing or ""
    if (
        row.expert_amount is not None
        and row.system_amount is not None
        and abs(row.system_amount - row.expert_amount)
        > 1e-9 * max(abs(row.expert_amount), 1e-300)
    ):
        return (
            "quantity",
            f"system {row.system_amount:g} vs expert {row.expert_amount:g}",
        )
    if (
        ef is not None
        and ef.value is not None
        and row.library_value is not None
        and abs(row.library_value - ef.value) > 1e-6 * abs(ef.value)
    ):
        return (
            "factor_value",
            f"library {row.library_value:.6g} vs expert {ef.value:.6g} ({ef.name})",
        )
    if row.scale is not None and abs(row.scale - 1.0) > 1e-9:
        return (
            "unit_conversion",
            f"system: 1 {row.unit} = {row.scale:g} {row.factor_unit}; expert x1",
        )
    return "unexplained", ""


# ---------------------------------------------------------------- 报告


def pct(x: float) -> str:
    return "n/a" if x == float("inf") else f"{x * 100:+.2f}%"


def write_report(
    reports: list[FileReport], skipped: list[tuple[str, str]], out: Path, mode: str
) -> None:
    out.mkdir(parents=True, exist_ok=True)
    lines = [
        "# End-to-end check against expert hotspot sheets (NFR-15)",
        "",
        (
            f"Run {datetime.now(UTC).astimezone():%Y-%m-%d %H:%M}; factors = the "
            f"expert's own; categories = {mode}; target: GWP per functional unit "
            f"within {TOTAL_TOLERANCE:.0%} of the expert's matrix result."
        ),
        "Local private report (data/private/e2e/), not for the repository.",
        "",
        "| File | Expert matrix result (kg CO2-eq / FU) | System | Difference | Within 1% | After sign fix | Flows counted | Differences |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in reports:
        lines.append(
            f"| {r.file} | {r.expert_total:.6g} | {r.system_total:.6g} | {pct(r.diff)} "
            f"| {'yes' if r.passed else '**no**'} "
            f"| {pct(rel_diff(r.system_total, r.sign_corrected_total)) if r.sign_corrected_total != r.expert_total else '—'} "
            f"| {r.coverage} | {len(r.differences)} |"
        )
    passed = sum(r.passed for r in reports)
    causes = Counter(f.cause for r in reports for f in r.differences)
    lines += [
        "",
        f"**{passed} of {len(reports)} files within {TOTAL_TOLERANCE:.0%}.**",
        "",
        "Differences by cause (all files): "
        + (", ".join(f"{k} {v}" for k, v in causes.most_common()) or "none"),
        "",
    ]
    if skipped:
        lines += ["Skipped:", ""] + [f"- {f}: {why}" for f, why in skipped] + [""]

    for r in reports:
        lines += [f"## {r.file}", ""]
        lines.append(
            f"Expert matrix result {r.expert_total:.6g}, system {r.system_total:.6g} "
            f"kg CO2-eq per FU ({pct(r.diff)}); {r.coverage}."
        )
        if r.sign_corrected_total != r.expert_total:
            lines.append(
                f"With the sign anomalies counted as positive (as the system does), the expert "
                f"total would be {r.sign_corrected_total:.6g} "
                f"({pct(rel_diff(r.system_total, r.sign_corrected_total))})."
            )
        lines += [""] + [f"- Note: {n}" for n in r.notes] + [""]
        for title, cells in (
            (("Tier 1", r.tier1), ("Tier 2", r.tier2)) if r.hotspot_compared else ()
        ):
            off = [c for c in cells if significant(c[3], c[2], r.expert_total)]
            lines.append(
                f"**Stage x {title}**: {len(cells)} cells, "
                f"{len(cells) - len(off)} agree within {CELL_TOLERANCE:.0%}"
                + ("." if not off else "; these differ:")
            )
            if off:
                lines += [
                    "",
                    "| Category | Stage | Expert | System | Difference |",
                    "|---|---|---|---|---|",
                ]
                lines += [
                    f"| {c} | {r.stages[i]} | {e:.4g} | {s:.4g} | {pct(rel_diff(s, e))} |"
                    for c, i, e, s in off
                ]
            lines.append("")
        diffs = r.differences
        if diffs:
            lines += ["**Flow differences, by stage**", ""]
            for stage in dict.fromkeys(f.stage for f in diffs):
                lines += [
                    f"*{stage}*",
                    "",
                    "| Flow | Expert | System | Difference | Likely cause | Detail |",
                    "|---|---|---|---|---|---|",
                ]
                for f in sorted(
                    (f for f in diffs if f.stage == stage),
                    key=lambda f: -abs((f.system or 0) - f.expert),
                ):
                    lines.append(
                        f"| {f.name} | {f.expert:.4g} | "
                        f"{'—' if f.system is None else format(f.system, '.4g')} | "
                        f"{pct(rel_diff(f.system or 0, f.expert))} | {CAUSES[f.cause]} | {f.detail} |"
                    )
                lines.append("")
        else:
            lines += ["No flow differs by more than 1%.", ""]

    (out / "end_to_end_report.md").write_text("\n".join(lines), encoding="utf-8")
    with (out / "end_to_end_flows.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                "file",
                "stage",
                "flow",
                "iso_row",
                "unit",
                "expert_amount",
                "system_amount",
                "expert_factor",
                "expert_factor_value",
                "library_value",
                "conversion",
                "expert_per_fu",
                "system_per_fu",
                "cause",
                "detail",
            ]
        )
        for r in reports:
            for f in r.flows:
                w.writerow(
                    [
                        r.file,
                        f.stage,
                        f.name,
                        f.iso_row,
                        f.unit,
                        f.expert_amount,
                        f.system_amount,
                        f.expert_factor,
                        f.expert_value,
                        f.library_value,
                        f.conversion,
                        f.expert,
                        f.system,
                        f.cause or "",
                        f.detail,
                    ]
                )


# ---------------------------------------------------------------- 入口


def check_files(
    files: list[Path], factors_csv: Path, llm=None
) -> tuple[list[FileReport], list[tuple[str, str]]]:
    """每个文件在同一个临时数据库里各建一个 datapoint 跑一遍；返回 (结果, 跳过的文件和原因)。"""
    reports, skipped = [], []
    with tempfile.TemporaryDirectory() as tmp:
        engine = make_engine(f"sqlite:///{Path(tmp) / 'e2e.db'}")
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            import_factors(session, factors_csv)
            session.commit()
            index = factor_index(session)
            gwp = session.scalar(
                select(ImpactCategory).where(ImpactCategory.code == GWP)
            )
            for path in files:
                expert = read_expert(path)
                if expert is None:
                    why = "no hotspot sheet (activity-list layout, allocation per man-day)"
                elif not expert.reference_total:
                    why = (
                        "the expert's result is 0 in this file (the factors are not linked "
                        "into Matrix B), so there is nothing to compare with"
                    )
                else:
                    why = None
                if why:
                    skipped.append((path.name, why))
                    print(f"skip  {path.name}: {why}")
                    continue
                try:
                    report = run_in_system(session, path, expert, index, gwp, llm)
                except ValueError as e:
                    skipped.append((path.name, str(e)))
                    print(f"skip  {path.name}: {e}")
                    session.rollback()
                    continue
                session.commit()
                reports.append(report)
                print(
                    f"{'ok  ' if report.passed else 'FAIL'}  {path.name}: {pct(report.diff)}, "
                    f"{len(report.differences)} flow differences"
                )
        engine.dispose()
    return reports, skipped


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "files",
        nargs="*",
        type=Path,
        help="Matrix files (default: every Matrix in --folder)",
    )
    parser.add_argument(
        "--folder", type=Path, default=ROOT.parent / "资料" / "导师Matrix全集"
    )
    parser.add_argument(
        "--factors", type=Path, default=ROOT / "data" / "private" / "factors.csv"
    )
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "private" / "e2e")
    parser.add_argument("--categories", choices=["expert", "system"], default="expert")
    args = parser.parse_args(argv)

    files = args.files or sorted(
        args.folder.rglob("Matrix*.xlsx"), key=lambda p: p.name
    )
    llm = None
    if args.categories == "system":
        from app.agent.llm import llm_from_env

        llm = llm_from_env(fallback=False)

    reports, skipped = check_files(files, args.factors, llm)
    write_report(reports, skipped, args.out, args.categories)
    print(
        f"{sum(r.passed for r in reports)}/{len(reports)} within {TOTAL_TOLERANCE:.0%} → {args.out / 'end_to_end_report.md'}"
    )


if __name__ == "__main__":
    main()
