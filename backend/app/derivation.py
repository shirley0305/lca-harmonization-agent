"""数量是怎么推算出来的（第 6 项：从问卷原始答案推算）。

专家的问卷式计算表（第三种版式）里，每个 flow 的数量（“Quantity (for input into LCA Platform)” 列）
是一个 Excel 公式，用到同一个块里的几行“参数”：

    行 21  Electricity (Laptop) | Input | Power rating              | 来源 | 65   | W
    行 22                                                                | =H21*0.001 | kW
    行 23                        Load Factor/Average Power Draw   |      | 0.6  | %    | Assumed
    行 24                        Operating hours for this stage   | 来源 | =H18 | hours        → L24 = H15*H22*H23*H24

导入时（只对计算表）从数量那一格顺着公式往回找，把用到的每一格记下来：名字（“Conversion factor”
列，那一行没有名字就用上面最近的名字 + 单位）、数值、单位、来源、备注、公式，以及来源属于哪一类：

    company     公司提供（来源写 provided / company）
    assumption  假设（来源或备注写 assum…）——研究员最该看的
    reference   文献 / 网页 / PCR
    calculated  这一格本身是公式
    not_stated  没写来源
    other_sheet 别的工作表的值（只记数值，不往下追）

存在 source_file.profile["derivation"]（只存用到的格子，不存整张表）。研究员改一个参数 →
用 app/excel_formula.py 按原公式重算所有用到它的 flow（见 app/api/derivation.py）。
11/2 用 18 个合同验证：1,482 / 1,489 个数量公式重算结果和 Excel 一致；
剩下 7 个是专家文件里坏掉的公式（#REF!），导入时记为数据问题（FR-16 的 broken_formula）。
"""

import io
import re
from dataclasses import dataclass, field
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils.cell import get_column_letter

from app.excel_formula import (
    Binary,
    Cell,
    Formula,
    FormulaError,
    Func,
    Node,
    Num,
    Ref,
    Unary,
)

KINDS = (
    "company",
    "assumption",
    "reference",
    "calculated",
    "not_stated",
    "other_sheet",
)

# 表头文字（小写）→ 用途
_COLUMNS = {
    "name": "activity data",
    "label": "conversion factor",
    "source": "source of conversion factor",
    "value": "quantity (provided by company)",
    "unit": "units/ref flow",
    "note": "remarks/assumptions",
    "quantity": "quantity (for input into lca platform)",
    "quantity_unit": "ref unit to match ef",
}


@dataclass
class Derivation:
    """一个计算表的推算过程：用到的格子 + 每个 flow 的数量在哪一格。"""

    sheet: str
    quantity_column: str  # 如 "L"
    cells: dict[str, dict[str, Any]] = field(default_factory=dict)
    broken: dict[int, str] = field(default_factory=dict)  # flow 行号 → 坏掉的公式

    def to_json(self) -> dict[str, Any]:
        return {
            "sheet": self.sheet,
            "quantity_column": self.quantity_column,
            "cells": self.cells,
        }


def _text(v) -> str:
    return "" if v is None else str(v).strip()


def classify(source: str, note: str, has_formula: bool) -> str:
    """参数的来源属于哪一类（看 “Source” 列，没写再看备注）。"""
    s = source.lower()
    if has_formula:
        return "calculated"
    if "assum" in s:
        return "assumption"
    if "provided" in s or "company" in s:
        return "company"
    if "calculat" in s:
        return "calculated"
    if s:
        return "reference"  # PCR、网址、“Based on industry productivity stats”…
    if re.search(r"\bassum", note, re.IGNORECASE):
        return "assumption"
    if "http" in note.lower():
        return "reference"
    return "not_stated"


def key_of(ref_sheet: str | None, col: int, row: int, sheet: str) -> str:
    """格子在 cells 里的名字：同一张表 “H15”，别的表 “'Overall Calculation'!E16”。"""
    addr = f"{get_column_letter(col)}{row}"
    return addr if ref_sheet in (None, sheet) else f"'{ref_sheet}'!{addr}"


def read_derivation(
    data: bytes, sheet: str, header_row: int, flow_rows: list[int]
) -> Derivation | None:
    """从计算表读出每个 flow 数量的推算过程；表头对不上（不是专家那种计算表）返回 None。"""
    wb = load_workbook(io.BytesIO(data))  # 要公式，不能 data_only
    cached_wb = []  # Excel 上次算好的值：只有公式用到别的工作表时才读（整本再读一遍要几秒）

    def cached(name: str, col: int, row: int):
        if not cached_wb:
            cached_wb.append(load_workbook(io.BytesIO(data), data_only=True))
        book = cached_wb[0]
        return book[name].cell(row, col).value if name in book.sheetnames else None

    ws = wb[sheet]
    header = [_text(c.value).lower() for c in ws[header_row]]
    cols: dict[str, int] = {}
    for key, label in _COLUMNS.items():
        if label in header:
            cols[key] = header.index(label) + 1
    if not {"label", "value", "quantity"} <= cols.keys():
        return None
    q_letter = get_column_letter(cols["quantity"])
    result = Derivation(sheet, q_letter)

    def at(row: int, key: str) -> str:
        return _text(ws.cell(row, cols[key]).value) if key in cols else ""

    def label_of(col: int, row: int) -> tuple[str, str]:
        """格子的名字和单位。"""
        if col == cols["quantity"]:
            # 别的 flow 的数量（如合计）：用那个块的活动名
            name = next(
                (at(r, "name") for r in range(row, header_row, -1) if at(r, "name")),
                "",
            )
            return (f"Quantity of {name}" if name else f"{q_letter}{row}"), at(
                row, "quantity_unit"
            )
        if col == cols["value"]:
            unit = at(row, "unit")
            label = at(row, "label")
            if label:
                return label, unit
            # 没有名字的行接着上面那个参数换算（如 寿命 5 年 → 下一行 =H16*(8*5*52) 小时）
            above = next(
                (
                    at(r, "label")
                    for r in range(row - 1, header_row, -1)
                    if at(r, "label")
                ),
                "",
            )
            name = at(row, "name")
            if name:
                return name, unit
            return (f"{above} ({unit})" if above and unit else above or f"H{row}"), unit
        # 表头上方的合同信息（如 C5 合同天数）：名字在 A 列
        return _text(ws.cell(row, 1).value).rstrip(
            "*:"
        ) or f"{get_column_letter(col)}{row}", ""

    queue: list[tuple[str | None, int, int]] = [
        (None, cols["quantity"], r) for r in flow_rows
    ]
    while queue:
        ref_sheet, col, row = queue.pop()
        key = key_of(ref_sheet, col, row, sheet)
        if key in result.cells:
            continue
        if ref_sheet not in (None, sheet):  # 别的工作表：只记 Excel 算好的值
            v = cached(ref_sheet, col, row)
            result.cells[key] = {
                "label": f"{ref_sheet} {get_column_letter(col)}{row}",
                "value": v if isinstance(v, (int, float)) else None,
                "unit": "",
                "source": f"Worksheet '{ref_sheet}'",
                "note": "",
                "formula": None,
                "kind": "other_sheet",
            }
            continue
        raw = ws.cell(row, col).value
        formula = raw if isinstance(raw, str) and raw.startswith("=") else None
        label, unit = label_of(col, row)
        source = at(row, "source") if col == cols["value"] else ""
        note = at(row, "note") if col in (cols["value"], cols["quantity"]) else ""
        if col == cols["value"] and not at(row, "label") and not at(row, "name"):
            # 接着上面那个参数换算的行（没有名字）：来源、备注沿用那个参数的
            for r in range(row - 1, header_row, -1):
                if at(r, "label") or at(r, "name"):
                    source = source or at(r, "source")
                    note = note or at(r, "note")
                    break
        entry: dict[str, Any] = {
            "label": label,
            "value": None,
            "unit": unit,
            "source": source,
            "note": note,
            "formula": formula,
            "kind": classify(source, note, formula is not None),
        }
        if formula is None:
            if isinstance(raw, (bool, int, float)):
                entry["value"] = float(raw)
            elif isinstance(raw, str) and raw.strip():
                try:
                    entry["value"] = float(raw)
                except ValueError:
                    entry["text"] = raw.strip()  # 文字（如 “Daily”）：公式用到会算不出
        result.cells[key] = entry
        if formula is None:
            continue
        try:
            refs = Formula.parse(formula).refs
        except FormulaError:
            entry["broken"] = True
            continue
        for ref in refs:
            for s, c, r in ref.cells:
                queue.append((s, c, r))

    # 算出每一格的值（公式格）；flow 的数量算不出来 → 记下坏掉的公式
    for key in list(result.cells):
        try:
            v = evaluate(result.cells, key, sheet)
        except FormulaError:
            continue
        if result.cells[key]["formula"]:
            result.cells[key]["value"] = v
    for r in flow_rows:
        key = f"{q_letter}{r}"
        try:
            evaluate(result.cells, key, sheet)
        except FormulaError:
            cell = result.cells.get(key, {})
            result.broken[r] = cell.get("formula") or ""
    for entry in result.cells.values():
        entry["original"] = entry["value"]
    return result


def evaluate(
    cells: dict[str, dict[str, Any]], key: str, sheet: str | None = None
) -> float:
    """按存下的格子算一格的值：公式格按公式算（用到的格子递归算），其余用存的数值。"""
    memo: dict[str, float | None] = {}

    def value_of(k: str, blank: float | None = 0.0, depth: int = 0) -> float | None:
        if depth > 200:
            raise FormulaError("The formulas refer to each other in a loop.")
        if k in memo:
            v = memo[k]
            return blank if v is None else v
        cell = cells.get(k)
        if cell is None:
            raise FormulaError(f"Cell {k} was not read from the file.")
        if cell.get("text") is not None:
            raise FormulaError(f"Cell {k} holds text ('{cell['text']}').")
        if cell.get("formula") and cell.get("kind") != "other_sheet":
            if cell.get("broken"):
                raise FormulaError(
                    f"The formula in {k} cannot be read: {cell['formula']}"
                )

            def lookup(s, c, r, blank=0.0):
                return value_of(key_of(s, c, r, sheet or ""), blank, depth + 1)

            v = Formula.parse(cell["formula"]).evaluate(lookup)
        else:
            v = cell.get("value")
        memo[k] = v
        return blank if v is None else v

    v = value_of(key)
    if v is None:
        raise FormulaError(f"Cell {key} is empty.")
    return v


def add_derivation(extraction, data: bytes) -> None:
    """导入计算表时：读推算过程存进 extraction.derivation；数量公式坏掉的 flow 记数据问题（FR-16）。"""
    rows = [f.source_row for f in extraction.flows]
    try:
        d = read_derivation(data, extraction.sheet, extraction.header_row, rows)
    except (FormulaError, KeyError, ValueError, TypeError, IndexError):
        # 推算过程只是附加信息：读不出来不影响导入
        return
    if d is None:
        return
    extraction.derivation = d.to_json()
    for row, formula in d.broken.items():
        extraction.flag(
            row,
            "broken_formula",
            f"Row {row}: the formula behind this quantity cannot be recalculated "
            f"({formula}); the value is the one Excel last saved.",
        )


# ---------- 人能看懂的式子 ----------

_OPS = {"+": " + ", "-": " − ", "*": " × ", "/": " ÷ ", "^": "^"}
_PREC = {"+": 1, "-": 1, "*": 2, "/": 2, "^": 3}


def _num(v: float) -> str:
    return f"{v:g}"


def describe(formula: str, cells: dict[str, dict[str, Any]], sheet: str = "") -> str:
    """=H15*H22*H23 → “Laptop × Power rating (kW) × Load Factor”。读不了的公式原样返回。"""
    try:
        tree = Formula.parse(formula).tree
    except FormulaError:
        return formula

    def name(ref: Ref) -> str:
        if ref.col2 is not None:
            return ref.address
        k = key_of(ref.sheet, ref.col, ref.row, sheet)
        return cells.get(k, {}).get("label") or ref.address

    def render(node: Node, parent: int = 0) -> str:
        if isinstance(node, Num):
            return _num(node.value)
        if isinstance(node, Cell):
            return name(node.ref)
        if isinstance(node, Unary):
            if node.op == "%":
                return f"{render(node.arg, 4)}%"
            return f"{'−' if node.op == '-' else ''}{render(node.arg, 4)}"
        if isinstance(node, Func):
            return f"{node.name}({', '.join(render(a) for a in node.args)})"
        if not isinstance(node, Binary):
            return "?"
        p = _PREC[node.op]
        text = render(node.left, p) + _OPS[node.op] + render(node.right, p + 1)
        return f"({text})" if p < parent else text

    return render(tree)
