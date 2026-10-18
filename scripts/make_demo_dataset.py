"""生成演示数据集：data/demo/demo_security_services.xlsx（Week 7）。

为什么要演示数据：给导师、答辩老师、demo 视频看系统时，不能用真实合同的数据。
做法（10/1 定）：用一个文献型的安保服务 Matrix 做底稿——它不是真实客户——
- 保留：活动名、单位、输入 / 输出 / 中间流、生命周期阶段、阶段之间的链（系统要处理的“结构”）
- 换掉：所有数量都乘一个随机系数（0.5–1.5 倍）再取 3 位有效数字 → 虚构值，数量级合理但不是原值
- 不带：专家选的因子、因子数值、其他工作表（ecoinvent 有许可限制，也不该出现在演示文件里）
- 文件里有一张 “About this file” 说明表，ISO 表名也写明 Demo

输出是和导师 Matrix 一样的 ISO 技术矩阵版式，系统可以直接导入（Upload 页拖进去即可）。
随机数用固定种子：每次生成的数量完全一样，可重现（xlsx 里记的保存时间会不同）。

运行（底稿在本机的资料文件夹里，不进仓库）：
    uv run scripts/make_demo_dataset.py "<底稿 Matrix 的路径>.xlsx"
"""

import argparse
import random
import sys
from math import floor, log10
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.matrix_extract import extract_matrix

OUT = ROOT / "data" / "demo" / "demo_security_services.xlsx"
SHEET = "Matrix (Demo) ISO"
SEED = 2026
NOTE = [
    "DEMO DATASET - for demonstrating the AI-Assisted LCA Platform only.",
    (
        "Activity names, units and life cycle stages are adapted from a literature-based "
        "security services example (not a real client)."
    ),
    (
        "ALL QUANTITIES ARE FICTITIOUS: each original value was multiplied by a random "
        "factor between 0.5 and 1.5 and rounded. Do not use them in any assessment."
    ),
    "No emission factors or factor values are included.",
]


def fictitious(value: float, rng: random.Random) -> float:
    """原值 × 0.5–1.5 的随机系数，取 3 位有效数字。"""
    v = value * rng.uniform(0.5, 1.5)
    if v == 0:
        return 0.0
    digits = 2 - floor(log10(abs(v)))
    return round(v, digits)


def build(source: Path) -> Workbook:
    m = extract_matrix(source.read_bytes())
    rng = random.Random(SEED)
    stages = m.stages
    first_stage_col = 6  # A 名称、B 单位、C 类型、D FU、E 空、F 起是阶段
    conv_col = first_stage_col + len(stages)

    wb = Workbook()
    about = wb.active
    about.title = "About this file"
    for i, line in enumerate(NOTE, start=1):
        about.cell(row=i, column=1, value=line)
    about["A1"].font = Font(bold=True)
    about.column_dimensions["A"].width = 120

    ws = wb.create_sheet(SHEET)
    ws.cell(row=1, column=first_stage_col, value="Primary Processes")
    header = ["Matrix A", "Unit", "Input/Output/Intermediate", "FU", None]
    header += stages + ["Conversion"]
    for c, v in enumerate(header, start=1):
        ws.cell(row=2, column=c, value=v)
    row = 3

    def put(name, unit, kind, values: dict[str, float], fu=0, conversion=None):
        nonlocal row
        ws.cell(row=row, column=1, value=name)
        ws.cell(row=row, column=2, value=unit)
        ws.cell(row=row, column=3, value=kind)
        ws.cell(row=row, column=4, value=fu)
        for i, s in enumerate(stages):
            if values.get(s):
                ws.cell(row=row, column=first_stage_col + i, value=values[s])
        if conversion is not None:
            ws.cell(row=row, column=conv_col, value=conversion)
        row += 1

    # 中间流：上一个阶段产出 1、下一个阶段消耗 1（结构，不是数量，原样保留）
    for link in m.links:
        put(
            link.flow_name,
            link.unit,
            "Intermediate",
            {link.from_stage: link.amount, link.to_stage: -link.amount},
        )
    # 最后一个阶段的产出 → 参考流（FU = 1）；换算系数也换成虚构值
    ref = m.reference_flow
    if ref is not None:
        put(
            ref.name,
            ref.unit,
            "Intermediate",
            {},
            fu=1,
            conversion=fictitious(ref.conversion_factor or 1.0, rng),
        )
    # 输入 / 输出：同一行（同名、同单位、同类型）在几个阶段都有数量 → 一行多列
    grouped: dict[tuple[int, str, str, str], dict[str, float]] = {}
    for f in m.flows:
        key = (f.source_row, f.name, f.unit, f.flow_type)
        grouped.setdefault(key, {})[f.stage] = f.raw_value
    for (_, name, unit, kind), values in sorted(grouped.items()):
        put(
            name,
            unit,
            kind.capitalize(),
            {s: fictitious(v, rng) for s, v in values.items()},
        )
    ws.cell(row=row + 1, column=1, value="Scaling Factor")  # 清单结束的标记
    ws.column_dimensions["A"].width = 55
    return wb


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", type=Path, help="底稿 Matrix（.xlsx）")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    wb = build(args.source)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(args.out)

    # 自检：用系统自己的抽取代码读回来，结构应和底稿一致
    original = extract_matrix(args.source.read_bytes())
    demo = extract_matrix(args.out.read_bytes())
    assert demo.stages == original.stages
    assert len(demo.flows) == len(original.flows)
    assert [(f.name, f.unit, f.stage) for f in demo.flows] == [
        (f.name, f.unit, f.stage) for f in original.flows
    ]
    assert len(demo.links) == len(original.links) and demo.reference_flow
    changed = sum(
        a.quantity != b.quantity
        for a, b in zip(demo.flows, original.flows, strict=True)
    )
    print(
        f"Wrote {args.out.relative_to(ROOT)}: {len(demo.flows)} activities in "
        f"{len(demo.stages)} stages, {len(demo.links)} stage links; "
        f"{changed}/{len(demo.flows)} quantities differ from the source."
    )


if __name__ == "__main__":
    main()
