"""数据整理的“脏表格”测试（12/20）：公司交来的表格千奇百怪，系统能不能读对？读错时有没有提醒研究员？

为什么要做：表头识别 + 列映射（app/column_mapping.py）以前只用 5 套手写的表头测过。真实的表还会有：
标题行、备注列、金额这种“也是数字”的干扰列、数字写成文字（“1,234.5”）、单位大小写和空格乱写、
阶段只写在每组第一行（合并单元格）、合计行、空行……这里自动生成几百张这样的表，量化三件事：
1. 列映射：每一列 猜对 / 猜错但标出来让研究员看（安全）/ 猜错又没标出来（危险，最重要的数字）
2. 研究员什么都不改、直接按猜测导入：活动名、数量、单位、阶段、方向各有多少读对
3. 研究员只改被标出来的列（模拟真实审核）：读对多少、平均每张表要动几列

数据：演示文件 data/demo/demo_security_services.xlsx（73 条活动，数量是虚构的、公开的），
所以输出 docs/evaluation/harmonization.json 可以进仓库。默认不调用 LLM（只测规则和列内容，最保守）；
加 --llm 会对规则认不出的列标题问 LLM（只发列标题，不发数据），可以看 LLM 能补回多少。

用法：
  uv run scripts/evaluate_harmonization.py                 # 300 张表，固定随机种子，结果可复现
  uv run scripts/evaluate_harmonization.py --tables 1000 --seed 7
  uv run scripts/evaluate_harmonization.py --llm           # 加上 LLM 猜列（花一点钱）
"""

import argparse
import json
import random
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.column_mapping import (
    IGNORE,
    extract_mapped,
    guess_columns,
)
from app.matrix_extract import MatrixExtractError, extract_matrix
from app.units import standardize

DEMO = ROOT / "data" / "demo" / "demo_security_services.xlsx"
RESULT = ROOT / "docs" / "evaluation" / "harmonization.json"
FIELDS = ("name", "quantity", "unit", "stage", "flow_type")

# 每种含义的几种常见写法；最后几个是规则词典里没有的说法（测“认不出时会不会标出来”）
HEADERS = {
    "name": ["Activity", "Item description", "Flow name", "Material", "Description",
             "Resource", "Activity name", "Item", "Line item", "Thing purchased"],
    "quantity": ["Quantity", "Qty", "Amount", "Consumption", "Usage", "Value",
                 "Total quantity", "How much", "Annual figure"],
    "unit": ["Unit", "UoM", "Units", "Unit of measure", "Measure", "Per"],
    "stage": ["Stage", "Phase", "Life cycle stage", "LCA stage", "Part of job", "Bucket"],
    "process": ["Process", "Step", "Process step", "Operation", "Sub-area"],
    "flow_type": ["Input/Output", "Direction", "Flow type", "I/O", "In or out"],
}  # fmt: skip
# 干扰列：文字的，和“也是数字”的（最容易被当成数量列）
NOISE_TEXT = ["Remarks", "Source", "Notes", "Data owner", "Comment"]
NOISE_NUMBER = ["Cost (SGD)", "Emission factor", "Row no.", "Year"]


def truth_flows() -> list[dict]:
    m = extract_matrix(DEMO.read_bytes())
    return [
        {"name": f.name, "quantity": f.quantity, "unit": f.unit, "stage": f.stage,
         "process": f.process, "flow_type": f.flow_type}
        for f in m.flows
    ]  # fmt: skip


def messy_unit(unit: str, rng: random.Random) -> str:
    u = unit
    if rng.random() < 0.3:
        u = u.lower() if rng.random() < 0.5 else u.upper()
    if rng.random() < 0.3:
        u += " "
    return u


def messy_number(x: float, rng: random.Random):
    if rng.random() < 0.3:
        return f"{x:,.6g}" if x < 1e6 else f"{x:,.2f}"  # 数字写成文字（可能带千分位）
    return x


def make_table(
    flows: list[dict], rng: random.Random
) -> tuple[list[list], dict[int, str], dict]:
    """生成一张脏表。返回 (行, 正确的列映射 列号 → 含义, 这张表用了哪些“脏法”)。"""
    roles = ["name", "quantity", "unit", "stage"]
    if rng.random() < 0.6:
        roles.append("process")
    if rng.random() < 0.6:
        roles.append("flow_type")
    columns = [(rng.choice(HEADERS[r]), r) for r in roles]
    noise = []
    if rng.random() < 0.6:
        noise.append((rng.choice(NOISE_TEXT), "noise_text"))
    if rng.random() < 0.5:
        noise.append((rng.choice(NOISE_NUMBER), "noise_number"))
    columns += noise
    rng.shuffle(columns)
    tricks = {
        "title_rows": rng.randint(0, 4),
        "merged_stage": rng.random() < 0.5,
        "total_rows": rng.random() < 0.3,
        "blank_rows": rng.random() < 0.3,
        "noise_text": any(k == "noise_text" for _, k in noise),
        "noise_number": any(k == "noise_number" for _, k in noise),
    }
    rows: list[list] = []
    for i in range(tricks["title_rows"]):
        rows.append(["Activity data – contract (demo)"] if i == 0 else [])
    rows.append([label for label, _ in columns])
    previous_stage = None
    for f in flows:
        if tricks["total_rows"] and previous_stage and f["stage"] != previous_stage:
            rows.append(_row(columns, {"name": "Total", "quantity": 999}, rng))
        if tricks["blank_rows"] and rng.random() < 0.05:
            rows.append([None] * len(columns))
        cells = dict(f)
        if tricks["merged_stage"] and f["stage"] == previous_stage:
            cells["stage"] = None
            cells["process"] = None if f["process"] == f["stage"] else f["process"]
        previous_stage = f["stage"]
        rows.append(_row(columns, cells, rng))
    truth = {
        i: (role if role in HEADERS else IGNORE) for i, (_, role) in enumerate(columns)
    }
    return rows, truth, tricks


def _row(columns, cells: dict, rng: random.Random) -> list:
    out = []
    for _, role in columns:
        if role == "quantity":
            out.append(messy_number(cells.get("quantity", 0), rng))
        elif role == "unit":
            out.append(messy_unit(cells.get("unit") or "", rng))
        elif role == "flow_type":
            d = cells.get("flow_type") or ""
            out.append(d.capitalize() if rng.random() < 0.5 else d.upper())
        elif role == "noise_text":
            out.append("see note")
        elif role == "noise_number":
            out.append(round(rng.uniform(1, 5000), 2))
        else:
            out.append(cells.get(role))
    return out


def compare(flows_out, truth: list[dict], mapping: dict[int, str]) -> Counter:
    """逐行比 5 个字段；行数对不上时多出 / 少掉的行整行算错。"""
    has = set(mapping.values())
    ok = Counter()
    for got, want in zip(flows_out, truth, strict=False):
        ok["name"] += got.name == want["name"]
        q1, u1 = standardize(got.quantity, got.unit)
        q2, u2 = standardize(want["quantity"], want["unit"])
        ok["unit"] += u1 == u2 and u1 is not None
        ok["quantity"] += (
            q1 is not None and q2 is not None and abs(q1 - q2) <= 1e-9 * max(1, abs(q2))
        )
        ok["stage"] += got.stage == want["stage"]
        # 表里没有方向列时，正确答案是“不知道”（None），由研究员 / 分类步骤补
        ok["flow_type"] += got.flow_type == (
            want["flow_type"] if "flow_type" in has else None
        )
    return ok


def run_import(rows, header_row: int, mapping: dict[int, str], truth: list[dict]):
    try:
        m = extract_mapped(rows, header_row, mapping, "Sheet1")
    except MatrixExtractError:
        return None
    return compare(m.flows, truth, mapping), len(m.flows)


def evaluate(n_tables: int, seed: int, llm=None) -> dict:
    rng = random.Random(seed)
    truth = truth_flows()
    n_rows = len(truth)
    header_ok = 0
    cols = Counter()  # correct / flagged_wrong / silent_wrong / flagged_correct
    silent_by_role = Counter()
    flagged_by_role = Counter()  # 被标出来要看一眼的列，按它真正的含义
    auto_fields, fixed_fields = Counter(), Counter()
    auto_failed = fixed_failed = 0
    auto_rows_ok = fixed_rows_ok = 0
    touches = []
    by_trick = {
        k: Counter()
        for k in ("noise_number", "merged_stage", "total_rows", "title_rows")
    }
    for _ in range(n_tables):
        rows, expected, tricks = make_table(truth, rng)
        header_idx = tricks["title_rows"]
        guess = guess_columns(rows, llm=llm)
        header_ok += guess.header_row == header_idx + 1
        guessed = {c.index: c for c in guess.columns}
        touched = 0
        fixed = {}
        silent_here = False
        for i, role in expected.items():
            c = guessed.get(i)
            got = c.role if c else IGNORE
            review = c.needs_review if c else True
            if got == role:
                cols["flagged_correct" if review else "correct"] += 1
            elif review:
                cols["flagged_wrong"] += 1
            else:
                cols["silent_wrong"] += 1
                silent_by_role[
                    role if role != IGNORE else f"{IGNORE} (taken as {got})"
                ] += 1
                silent_here = True
            if review:
                touched += 1
                flagged_by_role[role] += 1
            # 研究员只看被标出来的列，把它们改对；没标出来的照旧
            fixed[i] = role if review else got
        touches.append(touched)
        auto = {c.index: c.role for c in guess.columns}
        for (
            name,
            mapping,
            fields,
        ) in (("auto", auto, auto_fields), ("fixed", fixed, fixed_fields)):
            r = run_import(rows, guess.header_row, mapping, truth)
            if r is None:
                if name == "auto":
                    auto_failed += 1
                else:
                    fixed_failed += 1
                continue
            ok, count = r
            fields.update(ok)
            perfect = count == n_rows and all(ok[f] == n_rows for f in FIELDS)
            if name == "auto":
                auto_rows_ok += perfect
            else:
                fixed_rows_ok += perfect
                for k, counts in by_trick.items():
                    if tricks[k]:
                        counts["tables"] += 1
                        counts["perfect"] += perfect
                        counts["silent_wrong_tables"] += silent_here
    total_cols = sum(cols.values())
    denom = n_tables * n_rows

    def rate(c: Counter, failed: int) -> dict:
        return {f: round(c[f] / denom, 3) for f in FIELDS} | {"tables_refused": failed}

    return {
        "tables": n_tables,
        "seed": seed,
        "rows_per_table": n_rows,
        "llm": llm is not None,
        "header_row_found": round(header_ok / n_tables, 3),
        "columns": {
            "total": total_cols,
            "correct": round(cols["correct"] / total_cols, 3),
            "correct_but_flagged": round(cols["flagged_correct"] / total_cols, 3),
            "wrong_but_flagged": round(cols["flagged_wrong"] / total_cols, 3),
            "wrong_and_not_flagged": round(cols["silent_wrong"] / total_cols, 3),
            "not_flagged_errors_by_true_meaning": dict(silent_by_role),
            "flagged_by_true_meaning": dict(flagged_by_role.most_common()),
        },
        "import_without_any_review": rate(auto_fields, auto_failed)
        | {"tables_fully_correct": round(auto_rows_ok / n_tables, 3)},
        "import_after_fixing_flagged_columns": rate(fixed_fields, fixed_failed)
        | {"tables_fully_correct": round(fixed_rows_ok / n_tables, 3)},
        "columns_to_check_per_table": round(sum(touches) / n_tables, 2),
        "tables_with_nothing_to_check": round(sum(t == 0 for t in touches) / n_tables, 3),
        "after_fixing_by_trick": {
            k: {"tables": v["tables"],
                "fully_correct": round(v["perfect"] / v["tables"], 3) if v["tables"] else None}
            for k, v in by_trick.items()
        },
    }  # fmt: skip


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tables", type=int, default=300)
    ap.add_argument("--seed", type=int, default=20261220)
    ap.add_argument(
        "--llm", action="store_true", help="规则认不出的列标题问 LLM（只发标题）"
    )
    ap.add_argument("--out", type=Path, default=RESULT)
    args = ap.parse_args()
    llm = None
    if args.llm:
        from app.agent.llm import llm_from_env

        llm = llm_from_env(fallback=False)
    r = evaluate(args.tables, args.seed, llm)
    c = r["columns"]
    print(f"{r['tables']} messy tables × {r['rows_per_table']} rows (LLM: {r['llm']})")
    print(f"  header row found: {r['header_row_found']:.1%}")
    print(f"  columns: correct {c['correct']:.1%}, correct but flagged {c['correct_but_flagged']:.1%}, "
          f"wrong but flagged {c['wrong_but_flagged']:.1%}, WRONG AND NOT FLAGGED {c['wrong_and_not_flagged']:.1%}")  # fmt: skip
    print(f"  not-flagged errors: {c['not_flagged_errors_by_true_meaning']}")
    print(f"  flagged columns by true meaning: {c['flagged_by_true_meaning']}")
    for key in ("import_without_any_review", "import_after_fixing_flagged_columns"):
        v = r[key]
        print(f"  {key}: " + ", ".join(f"{f} {v[f]:.1%}" for f in FIELDS)
              + f"; fully correct tables {v['tables_fully_correct']:.1%}; refused {v['tables_refused']}")  # fmt: skip
    print(f"  columns to check per table: {r['columns_to_check_per_table']}; "
          f"tables with nothing to check: {r['tables_with_nothing_to_check']:.1%}")  # fmt: skip
    print(f"  after fixing, by trick: {r['after_fixing_by_trick']}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    stamp = {
        "date": datetime.now(UTC).date().isoformat(),
        "data": "demo file (fictitious quantities)",
    }
    args.out.write_text(json.dumps(stamp | r, indent=1) + "\n", encoding="utf-8")
    print(f"saved: {args.out}")


if __name__ == "__main__":
    main()
