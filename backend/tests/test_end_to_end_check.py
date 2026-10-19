"""端到端核对脚本（scripts/evaluate_end_to_end.py，NFR-15，#20）的测试。

真实的专家 Matrix 是 SIMTech 内部数据、不进仓库，所以这里现场生成一个照专家结构做的小 Matrix
（ISO 表 + EF sheet + Hotspot sheet，数字全是虚构的），检查脚本能：
- 和专家结果一致时报告一致（总量、阶段 × 类别、每条 flow）
- 因子库的值和专家用的值不同时，找出那条 flow 并说明原因
- 文件里符号写反的 flow：系统按正数算、专家矩阵减掉，能认出来并给出“改正符号后”的专家总量

虚构的手算（参考流：1 份服务 = 100 个功能单位）：
  Electricity  10 kWh × 0.5  = 5    → 0.05 / FU（阶段 S1）
  Paper         2 kg  × 3.0  = 6    → 0.06 / FU（阶段 S2）
  Waste (paper) 2 kg  × 1.5  = 3    → 0.03 / FU（阶段 S2）
  合计 0.14 kg CO2-eq / FU
"""

import csv
import sys
from pathlib import Path

import pytest
from openpyxl import Workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from evaluate_end_to_end import check_files, write_report

ISO = "Matrix (Test) ISO"
FLOWS = [  # (名字, 单位, 输入/输出, S1 数量, S2 数量, 专家因子值, 每 FU 排放)
    ("Electricity", "kWh", "input", -10, 0, 0.5, 0.05),
    ("Paper", "kg", "input", 0, -2, 3.0, 0.06),
    ("Waste (paper)", "kg", "output", 0, 2, 1.5, 0.03),
]
# Hotspot：Tier 1 / Tier 2（专家写法）
CATEGORIES = [
    ("Electricity", "Electricity (Cleaning related)"),
    ("Materials and equipment", "Materials and equipment (Office)"),
    ("Waste", "Waste (Office)"),
]
# EF sheet：(类型, SEFR/文献名, EF Data, ecoinvent 名, PCF excl.)
EXPERT_FACTORS = [
    ("SEFR/Literature", "SEFR - Grid EF", 0.5, None, 0.5),
    ("ecoinvent", None, None, "market for printed paper", 3.0),
    ("SEFR/Literature", "Incineration of paper", 1.5, None, 1.5),
]


def make_matrix(path: Path, waste_sign: int = 1) -> None:
    """waste_sign=-1：把输出 Waste (paper) 写成负数（专家文件里真实出现过的录入错误）。"""
    wb = Workbook()
    iso = wb.active
    iso.title = ISO
    names = [f[0] for f in FLOWS]
    iso.append(
        [None, None, None, None, None, "Primary Processes", None, None, "I/O Processes"]
    )
    iso.append(
        [
            "Matrix A",
            "Unit",
            "Input/Output/Intermediate",
            "FU",
            None,
            "S1",
            "S2",
            "Conversion",
            *names,
        ]
    )
    iso.append(
        ["Service (done S1)", "unit", "intermediate", 0, None, 1, -1, 0, 0, 0, 0]
    )
    iso.append(
        ["Service (done S2)", "unit", "intermediate", 0, None, 0, 1, -1, 0, 0, 0]
    )
    iso.append(["Service in m2", "m2", "intermediate", 1, None, 0, 0, 100, 0, 0, 0])
    first_flow_row = 6
    for k, (name, unit, io, s1, s2, _, _) in enumerate(FLOWS):
        sign = waste_sign if name == "Waste (paper)" else 1
        diag = [0, 0, 0]
        diag[k] = 1 if io == "input" else -1
        iso.append([name, unit, io, 0, None, s1, s2 * sign, 0, *diag])
    iso.append(["Spare 1"])
    iso.append([])
    iso.append(["Scaling Factor", None, None, None, None, 0.01, 0.01, 0.01])
    iso.append(["Matrix B (Emission Factor)"])
    iso.append(
        [
            "GWP100: total (SEFR+ecoinvent+litdata)",
            "kg CO2-Eq",
            None,
            None,
            None,
            None,
            None,
            None,
            *[f[5] for f in FLOWS],
        ]
    )
    iso.append([])
    iso.append(["Matrix G = B*s (Emissions)"])
    g = [f[6] * (waste_sign if f[0] == "Waste (paper)" else 1) for f in FLOWS]
    iso.append(
        [
            "GWP100: total (SEFR+ecoinvent+litdata)",
            "kg CO2-Eq/m2",
            None,
            None,
            None,
            None,
            None,
            None,
            *g,
        ]
    )

    ef = wb.create_sheet("EF")
    ef.append([None] * 9 + ["ecoinvent v3.11"])
    ef.append([None] * 9 + ["EF name"])
    for _ in range(3):
        ef.append([])
    ef.append(
        [
            "Activity",
            "Unit from Activity Data",
            None,
            "Name",
            "EF Data",
            "EF Unit",
            "type of EF ",
            "PCF excluding biogenic CO2 uptake",
            "GWP100: total (SEFR+ecoinvent+litdata)",
            None,
        ]
    )
    for (name, unit, io, *_), (kind, sefr, val, eco, pcf), flow in zip(
        FLOWS, EXPERT_FACTORS, FLOWS, strict=True
    ):
        ef.append([name, unit, io, sefr, val, None, kind, pcf, flow[5], eco])

    hs = wb.create_sheet("Hotspot categories")
    hs.append(["Hotspot analysis"])
    hs.append([])
    hs.append([None, "Emission breakdown"])
    hs.append([None, "S1", "S2", "Total"])
    per_flow = [
        (c, g[k] if FLOWS[k][3] else 0.0, g[k] if FLOWS[k][4] else 0.0)
        for k, c in enumerate(CATEGORIES)
    ]
    hs.append(["TIER 1 "])
    for t1 in ("Materials and equipment", "Electricity", "Waste", "Transport"):
        s1 = sum(v1 for c, v1, _ in per_flow if c[0] == t1)
        s2 = sum(v2 for c, _, v2 in per_flow if c[0] == t1)
        hs.append([t1, s1, s2, s1 + s2])
    total = sum(g)
    hs.append([None, None, None, total])
    hs.append([])
    hs.append(["TIER 2"])
    for (_, t2), v1, v2 in per_flow:
        hs.append([t2, v1, v2, v1 + v2])
    hs.append([None, None, None, total, True])
    hs.append(["TIER 3 - activity data"])
    hs.append(["Tier 1", "Tier 2", "Tier 3", "S1", "S2", "Total"])
    for k, ((t1, t2), v1, v2) in enumerate(per_flow):
        row = first_flow_row + k
        s1, s2 = (
            FLOWS[k][3],
            FLOWS[k][4] * (waste_sign if FLOWS[k][0] == "Waste (paper)" else 1),
        )
        hs.append([t1, t2, f"='{ISO}'!A{row}", v1, v2, v1 + v2, None, s1, s2])
    hs.append(["Another summary table below"])
    hs.append(
        ["Electricity", "Electricity (Office)", "Electricity", 999, 999]
    )  # 不是逐条表，不能读进来
    wb.save(path)


def make_factors(path: Path, incineration: float = 1.5) -> None:
    rows = [
        (
            "L001",
            "Grid EF",
            "kWh",
            "SG",
            "Literature / expert-derived (from Matrix EF sheet)",
            "",
            0.5,
        ),
        (
            "E00001",
            "market for printed paper",
            "kg",
            "RoW",
            "ecoinvent 3.11 cut-off",
            "printed paper",
            3.0,
        ),
        (
            "E00002",
            "market for printed paper",
            "kg",
            "GLO",
            "ecoinvent 3.11 cut-off",
            "printed paper",
            9.0,
        ),
        (
            "S0001",
            "Incineration of paper",
            "kg",
            "SG",
            "SEFR (NEA, 2024)",
            "",
            incineration,
        ),
    ]
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                "factor_id",
                "name",
                "unit",
                "geography",
                "source",
                "reference_product",
                "value",
                "value_unit",
            ]
        )
        w.writerows([*r, "kg CO2-eq"] for r in rows)


@pytest.fixture
def files(tmp_path):
    matrix, factors = tmp_path / "Matrix (Test).xlsx", tmp_path / "factors.csv"
    make_matrix(matrix)
    make_factors(factors)
    return matrix, factors


def test_system_agrees_with_the_expert_when_using_the_experts_factors(files, tmp_path):
    matrix, factors = files
    (report,), skipped = check_files([matrix], factors)
    assert skipped == []
    assert report.expert_total == pytest.approx(0.14)
    assert report.system_total == pytest.approx(0.14)
    assert report.passed and report.differences == []
    # 阶段 × 类别每一格都一致（Tier 2 用系统写法：Cleaning related → Service related）
    for _, _, expert, system in report.tier1 + report.tier2:
        assert system == pytest.approx(expert)
    assert (
        "Electricity (Service related)",
        0,
        pytest.approx(0.05),
        pytest.approx(0.05),
    ) in report.tier2
    # 同名的 ecoinvent 因子里挑数值和专家一样的那个（3.0，不是 9.0）
    paper = next(f for f in report.flows if f.name == "Paper")
    assert paper.library_value == 3.0
    write_report([report], skipped, tmp_path / "out", "expert")
    text = (tmp_path / "out" / "end_to_end_report.md").read_text(encoding="utf-8")
    assert "1 of 1 files within 1%" in text


def test_a_different_library_value_is_listed_with_its_cause(files, tmp_path):
    matrix, factors = files
    make_factors(factors, incineration=1.6)  # 因子库里的值和专家用的不一样
    (report,), _ = check_files([matrix], factors)
    assert report.system_total == pytest.approx(0.142)  # 0.14 + 2 × 0.1 / 100
    assert not report.passed  # 差 1.4%，超过 1%
    (diff,) = report.differences
    assert (diff.name, diff.stage, diff.cause) == (
        "Waste (paper)",
        "S2",
        "factor_value",
    )
    assert "1.6" in diff.detail and "1.5" in diff.detail


def test_a_sign_error_in_the_file_is_recognised(tmp_path):
    matrix, factors = tmp_path / "Matrix (Test).xlsx", tmp_path / "factors.csv"
    make_matrix(matrix, waste_sign=-1)
    make_factors(factors)
    (report,), _ = check_files([matrix], factors)
    assert report.expert_total == pytest.approx(0.08)  # 专家矩阵把 0.03 减掉了
    assert report.system_total == pytest.approx(0.14)  # 系统按正数算
    (diff,) = report.differences
    assert diff.cause == "sign" and "flagged at import" in diff.detail
    assert report.sign_corrected_total == pytest.approx(0.14)
