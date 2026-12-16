"""生成脱敏的计算表样例：data/demo/demo_calculation_sheet.xlsx（#10）。

为什么要它：第三种输入版式（问卷式计算表）要用接近真实结构的文件测试，但真实合同的计算表
不能进仓库。做法和 make_demo_dataset.py 一样，底稿用计算表里的文献型合同（L1，来源是招标文件，
不是真实客户）：
- 保留：表头、阶段编号和阶段名、过程、活动名、输入 / 输出 / 中间流、块的结构、单位
  （系统要处理的“结构”）
- 换掉：所有数量（公司给的数量、算好的 flow 数量）都乘一个随机系数（0.5–1.5 倍）再取
  3 位有效数字；中间流的 1 是结构，原样保留
- 说明列（Conversion factor）：只保留带算好数量的那几行（系统靠它判断 Total、给多条 flow
  起名），公司名换成 [company]；其余行统一写 “Conversion factor”
- 不带：表头上方的公司 / 合同信息、来源和链接、备注、Check、专家选的因子（EF selected）
- 第一张 “About this file” 说明表写明 DEMO / FICTITIOUS

随机数用固定种子，每次生成的数量一样。
运行（底稿在本机的资料文件夹里，不进仓库）：
    uv run scripts/make_demo_calculation_sheet.py "<Cleaning - Calculation.xlsx 的路径>" --sheet L1
"""

import argparse
import random
import re
import sys
from math import floor, log10
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.matrix_extract import CALC_QUANTITY, _find_calc_header, extract_matrix

OUT = ROOT / "data" / "demo" / "demo_calculation_sheet.xlsx"
SHEET = "Calculation (Demo)"
SEED = 2026
COMPANIES = ROOT / "data" / "private" / "company_names.txt"
NOTE = [
    "DEMO DATASET - for demonstrating and testing the AI-Assisted LCA Platform only.",
    (
        "Questionnaire-style calculation sheet. Stages, processes, activity names and units "
        "are adapted from a literature-based cleaning services example (not a real client)."
    ),
    (
        "ALL QUANTITIES ARE FICTITIOUS: each original value was multiplied by a random "
        "factor between 0.5 and 1.5 and rounded. Do not use them in any assessment."
    ),
    (
        "Company details, sources, remarks and selected emission factors are removed; "
        "most conversion-factor descriptions are replaced by a generic label."
    ),
]
# 表头的列（按表头文字找）：保留哪些、数量换成虚构值的是哪些
KEEP = {
    "life cycle stage",
    "process",
    "activity data",
    "input/output/intermediate",
    "units/ref flow",
    "ref unit to match ef",
}
FICTITIOUS = {"quantity (provided by company)", CALC_QUANTITY}
LABEL = "conversion factor"


def fictitious(value: float, rng: random.Random) -> float:
    """原值 × 0.5–1.5 的随机系数，取 3 位有效数字。"""
    v = value * rng.uniform(0.5, 1.5)
    if v == 0:
        return 0.0
    digits = 2 - floor(log10(abs(v)))
    return round(v, digits)


def scrubber():
    names = []
    if COMPANIES.exists():
        names = [
            n.strip()
            for n in COMPANIES.read_text(encoding="utf-8").splitlines()
            if n.strip()
        ]

    def scrub(text: str) -> str:
        for n in names:
            text = re.sub(
                rf"\b{re.escape(n)}\b", "[company]", text, flags=re.IGNORECASE
            )
        return text

    return scrub, names


def build(source: Path, sheet: str) -> Workbook:
    wb_in = load_workbook(source, read_only=True, data_only=True)
    try:
        rows = [list(r) for r in wb_in[sheet].iter_rows(values_only=True)]
    finally:
        wb_in.close()
    h = _find_calc_header(rows)
    if h is None:
        raise SystemExit(f"'{sheet}' is not a calculation sheet.")
    labels = [str(v).strip().lower() if v is not None else "" for v in rows[h]]
    c_io = next(i for i, v in enumerate(labels) if v.startswith("input/output"))
    c_qty = labels.index(CALC_QUANTITY)
    # 阶段名在 “Life Cycle Stage” 右边那一列，它的表头是空的：也要保留
    c_stage_name = labels.index("life cycle stage") + 1
    rng = random.Random(SEED)
    scrub, _ = scrubber()

    wb = Workbook()
    about = wb.active
    about.title = "About this file"
    for i, line in enumerate(NOTE, start=1):
        about.cell(row=i, column=1, value=line)
    about["A1"].font = Font(bold=True)
    about.column_dimensions["A"].width = 120

    ws = wb.create_sheet(SHEET)
    ws.cell(row=1, column=1, value="DEMO calculation sheet (fictitious quantities)")
    ws.cell(row=1, column=1).font = Font(bold=True)
    for c, v in enumerate(rows[h], start=1):  # 表头原样
        ws.cell(row=3, column=c, value=v)
    out_row = 4
    for r in rows[h + 1 :]:
        r = r + [None] * (len(labels) - len(r))
        if not any(v not in (None, "") for v in r[: len(labels)]):
            out_row += 1  # 空行也保留（块之间的间隔）
            continue
        intermediate = str(r[c_io] or "").strip().lower().startswith("intermediate")
        for c, label in enumerate(labels):
            v = r[c]
            if v in (None, ""):
                continue
            if label in KEEP or c == c_stage_name:
                value = scrub(v) if isinstance(v, str) else v
            elif label in FICTITIOUS and isinstance(v, (int, float)):
                value = v if intermediate else fictitious(float(v), rng)
            elif label == LABEL:
                has_qty = isinstance(r[c_qty], (int, float))
                value = scrub(str(v)) if has_qty else "Conversion factor"
            else:
                continue  # 来源、备注、Check、EF selected：不带
            ws.cell(row=out_row, column=c + 1, value=value)
        out_row += 1
    for col, width in zip("ABCDEF", (8, 28, 30, 45, 14, 40), strict=True):
        ws.column_dimensions[col].width = width
    return wb


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", type=Path, help="底稿计算表（.xlsx）")
    parser.add_argument("--sheet", default="L1")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    wb = build(args.source, args.sheet)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(args.out)

    # 自检：用系统自己的抽取代码读回来，结构应和底稿一致、数量都换了、没有公司名
    original = extract_matrix(args.source.read_bytes(), sheet=args.sheet)
    data = args.out.read_bytes()
    demo = extract_matrix(data, sheet=SHEET)
    _, names = scrubber()
    assert demo.stages == original.stages
    assert [(f.unit, f.stage, f.process, f.flow_type) for f in demo.flows] == [
        (f.unit, f.stage, f.process, f.flow_type) for f in original.flows
    ]
    assert len(demo.links) == len(original.links)
    changed = sum(
        a.quantity != b.quantity
        for a, b in zip(demo.flows, original.flows, strict=True)
    )
    wb = load_workbook(args.out, read_only=True)
    text = " ".join(
        str(v)
        for ws in wb.worksheets
        for row in ws.iter_rows(values_only=True)
        for v in row
        if v is not None
    ).lower()
    wb.close()
    # 按整词查，避免短名字误报到更长的单词里（比如 “cat” 和 “category”）
    leaked = [n for n in names if re.search(rf"\b{re.escape(n.lower())}\b", text)]
    assert not leaked, f"company names left in the demo file: {leaked}"
    print(
        f"Wrote {args.out.relative_to(ROOT)}: {len(demo.flows)} activities in "
        f"{len(demo.stages)} stages, {len(demo.links)} stage links, "
        f"{len(demo.warnings)} warnings; {changed}/{len(demo.flows)} quantities differ "
        "from the source."
    )


if __name__ == "__main__":
    main()
