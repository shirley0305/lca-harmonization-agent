"""从 Matrix 的 LCIA sheet 导出 ecoinvent 因子在多个影响指标下的值（LCA 第 ③ 步 LCIA 用）。

用法（在 build_clean_dataset.py 之后运行；因子编号 E00001… 与 factors.csv 一致）：
  uv run scripts/build_factor_impacts.py <Matrix 文件夹> data/private

输出（放在 data/private/，不进 Git）：
  impact_categories.csv  指标清单：code、method、name、unit（GWP100 不在这里，它的值就是 factors.csv 的 value）
  factor_impacts.csv     长表：factor_code、category_code、value（每个 ecoinvent 因子 × 每个指标一行）

导出哪些指标（按表头的 Method + Category 找列，不写死列号）：
  - Cumulative Energy Demand (CED) / total                → ced_total（MJ-Eq）
  - ReCiPe 2016 v1.03, midpoint (H) 的 17 个类别（不含 climate change，GWP 用专家口径的 gwp100）
    → recipe_h_<类别>，例如 recipe_h_water_use（m3）
SEFR 和文献因子只有 GWP，不在这里。
"""

import csv
import glob
import os
import re
import sys

import openpyxl

SRC, OUT = sys.argv[1], sys.argv[2]
RECIPE_H = "ReCiPe 2016 v1.03, midpoint (H)"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


# 和 build_clean_dataset.py 读同一个文件（24 个 Matrix 的 LCIA sheet 完全相同）
lcia_file = sorted(glob.glob(os.path.join(SRC, "**", "Matrix*.xlsx"), recursive=True))[0]
ws = openpyxl.load_workbook(lcia_file, read_only=True, data_only=True)["LCIA"]
rows = ws.iter_rows(values_only=True)
method, category, _indicator, unit = (next(rows) for _ in range(4))

# 1. 找出要导出的列：{列号: (code, method, name, unit)}
columns = {}
for j, m in enumerate(method):
    c = category[j]
    if m == "Cumulative Energy Demand (CED)" and c == "total":
        columns[j] = ("ced_total", m, "cumulative energy demand: total", unit[j])
    elif m == RECIPE_H and c != "climate change":
        columns[j] = (f"recipe_h_{slug(c)}", m, c, unit[j])
assert len(columns) == 18, f"expected CED total + 17 ReCiPe (H) columns, found {len(columns)}"

# 2. 逐行导出；编号规则与 build_clean_dataset.py 完全相同（第 i 行 → E{i:05d}，空行也计数）
values = []
for i, r in enumerate(rows, 1):
    if not r[1]:
        continue
    code = f"E{i:05d}"
    for j, (cat_code, *_rest) in columns.items():
        if r[j] is not None:
            values.append((code, cat_code, r[j]))

with open(os.path.join(OUT, "impact_categories.csv"), "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(["code", "method", "name", "unit"])
    w.writerows(columns.values())

with open(os.path.join(OUT, "factor_impacts.csv"), "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(["factor_code", "category_code", "value"])
    w.writerows(values)

print(f"categories: {len(columns)}  values: {len(values)}  (from {os.path.basename(lcia_file)})")
