"""核对推算过程（第 6 项）：系统按存下的参数和公式重算每个 flow 的数量，要和专家计算表里的值一样。

为什么要做：研究员改一个假设后，系统按原公式重算数量。这只有在“不改任何参数时，重算结果 = Excel 的结果”
成立时才可信。这个脚本对每一张计算表走一遍系统的正式代码（extract_matrix → read_derivation → evaluate），
逐个 flow 比较，并统计参数的来源类别（公司提供 / 假设 / 文献 / 没写来源…）。

用法（专家数据只在本地）：
  uv run scripts/check_derivations.py                          # 资料/导师Matrix全集 里所有 *Calculation*.xlsx
  uv run scripts/check_derivations.py "<某个计算表>.xlsx"

11/2 结果（Cleaning - Calculation.xlsx，18 张计算表）：1,406 个 flow 全部一致；坏掉的公式 0 个用到 flow 上。
"""

import argparse
import collections
import math
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from openpyxl import load_workbook

from app.derivation import KINDS, evaluate, read_derivation
from app.excel_formula import FormulaError
from app.matrix_extract import (
    CALCULATION_SHEET,
    MatrixExtractError,
    extract_matrix,
)


def check(path: Path) -> collections.Counter:
    data = path.read_bytes()
    total: collections.Counter = collections.Counter()
    for sheet in load_workbook(path, read_only=True).sheetnames:
        try:
            ex = extract_matrix(data, sheet=sheet)
        except MatrixExtractError:
            continue
        if ex.layout != CALCULATION_SHEET or ex.sheet != sheet:
            continue
        d = read_derivation(
            data, sheet, ex.header_row, [f.source_row for f in ex.flows]
        )
        if d is None:
            print(f"  {sheet}: header not recognised")
            continue
        n = collections.Counter()
        for f in ex.flows:
            key = f"{d.quantity_column}{f.source_row}"
            try:
                v = evaluate(d.cells, key, sheet)
            except FormulaError as e:
                n["cannot recalculate"] += 1
                print(f"    row {f.source_row} {f.name}: {e}")
                continue
            same = math.isclose(v, f.raw_value, rel_tol=1e-9, abs_tol=1e-12)
            n["same" if same else "different"] += 1
            if not same:
                print(
                    f"    row {f.source_row} {f.name}: {v} vs {f.raw_value} in the file"
                )
        inputs = [c for c in d.cells.values() if not c["formula"]]
        n.update(f"input: {c['kind']}" for c in inputs)
        print(
            f"  {sheet}: {len(ex.flows)} flows, {n['same']} same, {n['different']} different, "
            f"{n['cannot recalculate']} cannot recalculate"
        )
        total += n
    return total


def main() -> None:
    warnings.filterwarnings("ignore")  # openpyxl：条件格式等扩展读不了的提示
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument(
        "--folder", type=Path, default=ROOT.parent / "资料" / "导师Matrix全集"
    )
    args = parser.parse_args()
    files = args.files or sorted(args.folder.rglob("*Calculation*.xlsx"))
    total: collections.Counter = collections.Counter()
    for path in files:
        print(path.name)
        total += check(path)
    print(
        f"\nFlows: {total['same']} same, {total['different']} different, "
        f"{total['cannot recalculate']} cannot recalculate"
    )
    inputs = sum(total[f"input: {k}"] for k in KINDS)
    print(f"Parameters typed into the sheets: {inputs}")
    for k in KINDS:
        if total[f"input: {k}"]:
            print(
                f"  {k:12} {total[f'input: {k}']:5}  ({total[f'input: {k}'] / inputs:.0%})"
            )


if __name__ == "__main__":
    main()
