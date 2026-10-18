"""从导师 Matrix 的 Hotspot categories sheet 抽取专家给每条 flow 标的类别 → 分类的评估答案。

用法（输出在 data/private/，不进 Git）：
  uv run scripts/build_category_answers.py <Matrix 文件夹> data/private/category_answers.csv

Hotspot sheet 第 37 行起每行对应 ISO 表的一行：A 列 Tier 1、B 列 Tier 2、C 列是指向 ISO 表那一行的公式
（如 ='Matrix (L5) ISO'!A8 → ISO 第 8 行）。用 matrix_extract 读出同一个文件的 flow（带 ISO 行号），
按行号对上，就知道每条活动（名字、阶段）的专家类别。少数文件 C 列直接写活动名（没有公式），
就按名字（不分大小写，按出现顺序）对应。
Tier 2 = Tier 1 + 范围：(Office) → office、(Employee Commute) → commute、(… related) → service。
只有清洁 / 安保 Matrix 有这张表；专业服务（活动清单版式）没有，跳过。
"""

import csv
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.matrix_extract import MatrixExtractError, extract_matrix  # noqa: E402

TIER1 = {"Materials and equipment", "Electricity", "Waste", "Transport"}
ROW_REF = re.compile(r"!\$?[A-Z]+\$?(\d+)\s*$")
FIELDS = [
    "industry",
    "source_file",
    "source_row",
    "activity",
    "unit",
    "stage",
    "flow_type",
    "tier1",
    "scope",
    "tier2",
]


def scope_of(tier2: str) -> str | None:
    if tier2.endswith("(Office)"):
        return "office"
    if tier2.endswith("(Employee Commute)"):
        return "commute"
    if tier2.endswith("related)"):
        return "service"
    return None


def hotspot_labels(path: Path) -> tuple[dict, dict]:
    """返回 (ISO 行号 → (Tier 1, Tier 2), 活动名 → [(Tier 1, Tier 2), …])。没有 Hotspot sheet 都为空。"""
    wb = load_workbook(path, read_only=True)  # 要公式（C 列），不要值
    names = [s for s in wb.sheetnames if "hotspot" in s.lower()]
    if not names:
        return {}, {}
    by_row, by_name = {}, defaultdict(list)
    for a, b, c in wb[names[0]].iter_rows(min_row=37, max_col=3, values_only=True):
        if not (isinstance(a, str) and a.strip() in TIER1 and isinstance(b, str)):
            continue
        c = getattr(c, "text", c)  # 数组公式对象 → 公式文字
        label = (a.strip(), b.strip())
        m = ROW_REF.search(str(c or ""))
        if m:
            by_row[int(m.group(1))] = label
        elif isinstance(c, str) and c.strip() and not c.startswith("="):
            by_name[c.strip().lower()].append(label)
    return by_row, by_name


def main(folder: str, out: str) -> None:
    rows = []
    for path in sorted(Path(folder).rglob("Matrix*.xlsx")):
        by_row, by_name = hotspot_labels(path)
        if not by_row and not by_name:
            print(f"skip (no hotspot sheet): {path.name}")
            continue
        try:
            extraction = extract_matrix(path.read_bytes())
        except MatrixExtractError as e:
            print(f"skip ({e.code}): {path.name}")
            continue
        industry = "cleaning" if "Cleaning" in path.name else "security"
        matched = 0
        for flow in extraction.flows:
            label = by_row.get(flow.source_row)
            if label is None and by_name.get(flow.name.strip().lower()):
                label = by_name[flow.name.strip().lower()].pop(0)
            if label is None:
                continue
            tier1, tier2 = label
            rows.append(
                {
                    "industry": industry,
                    "source_file": path.name,
                    "source_row": flow.source_row,
                    "activity": flow.name,
                    "unit": flow.unit,
                    "stage": flow.stage,
                    "flow_type": flow.flow_type,
                    "tier1": tier1,
                    "scope": scope_of(tier2),
                    "tier2": tier2,
                }
            )
            matched += 1
        print(f"{path.name}: {len(extraction.flows)} flows, {matched} labelled")

    Path(out).parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows(rows)

    # 一致性：同一个活动名（不分大小写）在不同合同 / 阶段里是否总被标成同一类
    by_name = defaultdict(Counter)
    for r in rows:
        by_name[r["activity"].strip().lower()][(r["tier1"], r["scope"])] += 1
    mixed = {n: c for n, c in by_name.items() if len(c) > 1}
    print(f"\n{len(rows)} labelled flows, {len(by_name)} distinct activity names")
    print(f"tier1: {Counter(r['tier1'] for r in rows)}")
    print(f"scope: {Counter(r['scope'] for r in rows)}")
    print(f"names labelled more than one way: {len(mixed)}")
    for n, c in list(mixed.items())[:15]:
        print(f"  {n}: {dict(c)}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
