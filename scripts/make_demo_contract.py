"""生成脱敏的专业服务合同样例：data/demo/demo_contract.xlsx（12/15）。

为什么要它：演示、截图、视频、答辩都只能用演示数据。前两个样例是矩阵版式和计算表版式，
还缺“活动清单 + 按人日分摊”这种（专业服务的 Matrix）——分摊功能要靠它演示。
做法和 make_demo_dataset.py 一样，底稿是一份专业服务的 Matrix（不进仓库）：
- 保留：阶段、过程、活动名、单位、一组一组的结构（系统要处理的“结构”）
- 换掉：所有数量 × 0.5–1.5 的随机系数再取 3 位有效数字；分摊用的两个人日数也换成虚构值
- 不带：公司和合同信息、专家选的因子和结果、汇总表里的算式、其他工作表
- 第一张 “About this file” 说明表写明 DEMO / FICTITIOUS；工作表名不带任何真实名字

随机数用固定种子，每次生成的数量一样。
运行：
    uv run scripts/make_demo_contract.py "<底稿 Matrix 的路径>.xlsx"
"""

import argparse
import random
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

from make_demo_dataset import fictitious

from app.matrix_extract import ACTIVITY_LIST, extract_matrix

OUT = ROOT / "data" / "demo" / "demo_contract.xlsx"
SHEET = "Contract demo ISO"
SEED = 2026
NOTE = [
    "DEMO DATASET - for demonstrating the AI-Assisted LCA Platform only.",
    (
        "Professional services contract in the activity-list layout. Stages, processes, "
        "activity names and units follow a typical professional services inventory."
    ),
    (
        "ALL QUANTITIES ARE FICTITIOUS, including the man-days used for the allocation: "
        "each original value was multiplied by a random factor between 0.5 and 1.5 and "
        "rounded. Do not use them in any assessment."
    ),
    "No company details, emission factors, results or sources are included.",
]


def build(source: Path) -> Workbook:
    m = extract_matrix(source.read_bytes())
    if m.layout != ACTIVITY_LIST or m.allocation is None:
        raise SystemExit(
            "The source must be an activity-list Matrix with an allocation."
        )
    rng = random.Random(SEED)

    wb = Workbook()
    about = wb.active
    about.title = "About this file"
    for i, line in enumerate(NOTE, start=1):
        about.cell(row=i, column=1, value=line)
    about["A1"].font = Font(bold=True)
    about.column_dimensions["A"].width = 120

    ws = wb.create_sheet(SHEET)
    ws.append([])
    ws.append([])
    header = ["", "Life Cycle Stage", None, "Process", "Activity Data"]
    ws.append(header + ["Activity Data Amount", "Unit"])
    # 阶段、过程只写在每组第一行（和原文件一样），往下沿用
    last_stage = last_process = None
    for f in sorted(m.flows, key=lambda f: f.source_row):
        stage = f.stage if f.stage != last_stage else None
        number = m.stages.index(f.stage) + 1 if stage else None
        process = f.process if (stage or f.process != last_process) else None
        ws.append(
            [None, number, stage, process, f.name, fictitious(f.raw_value, rng), f.unit]
        )
        last_stage, last_process = f.stage, f.process

    a = m.allocation
    year = fictitious(a.total, rng)
    contract = fictitious(a.amount, rng)
    number = m.stages.index(a.stage) + 1
    contract_stage = next(s for s in m.stages if s != a.stage)
    ws.append([])
    ws.append([None] * 6 + ["Further Analysis"])
    ws.append([None] * 5 + [number, a.stage, "Total emissions/year"])
    ws.append([None] * 7 + [f"Total {a.basis}/year", year])
    ws.append(
        [None] * 5
        + [
            m.stages.index(contract_stage) + 1,
            contract_stage,
            "Total emissions/contract",
        ]
    )
    ws.append([None] * 7 + [f"Total {a.basis}/contract", contract])
    ws.column_dimensions["E"].width = 60
    ws.column_dimensions["H"].width = 28
    return wb


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", type=Path, help="底稿 Matrix（.xlsx）")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    wb = build(args.source)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(args.out)

    # 自检：用系统自己的抽取代码读回来，结构应和底稿一致、数量都不同
    original = extract_matrix(args.source.read_bytes())
    demo = extract_matrix(args.out.read_bytes())
    assert demo.layout == ACTIVITY_LIST and not demo.warnings, demo.warnings
    assert demo.stages == original.stages
    assert [(f.name, f.unit, f.stage) for f in demo.flows] == [
        (f.name, f.unit, f.stage) for f in original.flows
    ]
    assert demo.allocation and demo.allocation.stage == original.allocation.stage
    assert demo.allocation.amount != original.allocation.amount
    assert demo.allocation.total != original.allocation.total
    changed = sum(
        a.quantity != b.quantity
        for a, b in zip(demo.flows, original.flows, strict=True)
        if b.quantity
    )
    print(
        f"Wrote {args.out.relative_to(ROOT)}: {len(demo.flows)} activities in "
        f"{len(demo.stages)} stages; {changed} quantities differ from the source; "
        f"allocation {demo.allocation.amount:g} of {demo.allocation.total:g} "
        f"{demo.allocation.basis}."
    )


if __name__ == "__main__":
    main()
