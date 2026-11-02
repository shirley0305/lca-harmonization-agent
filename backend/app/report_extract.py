"""从 LCA 报告（Word .docx）的清单表里抽取活动（Should S3，FR-20：多来源输入）。

报告和 Matrix 不一样：清单不在一张大表里，而是每个过程一张小表，散在正文中间：

    Heading 1:  LCA of … – Mechanical Process          ← 大标题 = 生命周期阶段（取最后一个破折号后面的部分）
    Table 2:    Process | Feeding        | Quantity | Unit (per day)   ← 表头第二格 = 过程名
                Inputs  | Spent LIB      | 3150     | kg
                        | Electricity    | N/A      | kWh              ← 方向只写在每组第一行（合并单元格），往下沿用
                Outputs | Sorted/Prepared/Fed LIB | 3150 | kg
    Table 3:    Process | Discharge      | Quantity | Unit (per day)
                Inputs  | Fed LIB        | 3150     | kg               ← 上一个过程的产出 = 中间流（不算活动，连成链）

规则（看 CSIRO–A*STAR WP3 报告的 40 张表定的，见 Project 文档 05）：
- 清单表 = 第一行是 “Process | <过程名> | Quantity | Unit…” 的表；其他表（结果、热点、因子对应、水平衡）不读
- 过程名叫 “Overall / Total / Summary” 的表是前面各表的汇总，不读（否则重复计算），给一条提示
- 中间流：某过程的产出和另一个过程的投入同名（去掉括号说明、不分大小写）→ 一条链，两边都不算活动。
  名字不同但下一张表的第一个投入和上一张表的某个产出数量、单位相同（“Sorted/Prepared/Fed LIB” → “Fed LIB”）
  → 也算一条链，给一条提示让研究员核对
- 数量的写法（报告是给人读的，不是给程序读的）：
    “1294-1400” 范围 → 取中间值，给提示；“<3000” → 取 3000，给提示；“15,560” → 15560
    “6000 (recycled water)” → 6000，括号里的说明并进活动名（再生水和自来水要配不同的因子）
    “N/A”、“~0”、“close to 0”、“0”、“(considered as BM)” → 不是活动，跳过并说明
- 报告没有参考流（功能单位写在正文里），研究员在 Goal & Scope 里填；数量照报告原样（常是“每天”）

.docx 就是一个 zip，正文在 word/document.xml：清单表很规整，用 zipfile + defusedxml 直接读，不需要 python-docx。
输出和 Matrix 一样的 MatrixExtraction，所以导入、分类、匹配、Process Map 都不用改。
"""

import re
import zipfile
from dataclasses import dataclass
from io import BytesIO

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import ParseError, fromstring

from app.matrix_extract import (
    ExtractedFlow,
    Issue,
    MatrixExtractError,
    MatrixExtraction,
    StageLink,
)

REPORT_TABLES = "report_tables"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
SUMMARY_NAMES = {"overall", "total", "summary"}
DEFAULT_STAGE = "Process"  # 报告里清单表之前没有大标题时
DASHES = re.compile(r"\s[–—-]\s")  # “LCA of X – Mechanical Process” 里的破折号
NUMBER = r"\d[\d,]*(?:\.\d+)?"
ABOUT_ZERO = re.compile(
    r"^(~\s*0|close to 0|approx(?:imately)?\.? 0|≈\s*0)$", re.IGNORECASE
)


# ---------- 读 .docx ----------


@dataclass
class DocTable:
    number: int  # 第几张表（从 1 开始，和报告里 “Table N” 一般一致）
    heading: str  # 表前面最近的 Heading 1
    rows: list[list[str]]  # 合并单元格已展开：横向合并占几列就补几个空格子


def read_docx_tables(data: bytes) -> list[DocTable]:
    """按出现顺序读出所有表格（只读最外层的表，表里套的表不管）。"""
    try:
        with zipfile.ZipFile(BytesIO(data)) as z:
            # defusedxml：上传的文件不可信，拒绝实体展开（“XML 炸弹”）和外部实体（bandit B314）
            root = fromstring(z.read("word/document.xml"))
    except (zipfile.BadZipFile, KeyError, ParseError, DefusedXmlException) as e:
        raise MatrixExtractError(
            "unreadable_file", "The file could not be read as a Word document."
        ) from e
    body = root.find(f"{W}body")
    tables: list[DocTable] = []
    heading = ""
    for el in body if body is not None else []:
        if el.tag == f"{W}p":
            style = el.find(f"{W}pPr/{W}pStyle")
            name = style.get(f"{W}val", "") if style is not None else ""
            text = _text(el)
            if text and name.lower().replace(" ", "") == "heading1":
                heading = text
        elif el.tag == f"{W}tbl":
            tables.append(DocTable(len(tables) + 1, heading, _table_rows(el)))
    return tables


def _text(el) -> str:
    """一个段落 / 单元格的文字；单元格里的几个段落用空格连起来。"""
    paragraphs = el.iter(f"{W}p") if el.tag != f"{W}p" else [el]
    parts = ["".join(t.text or "" for t in p.iter(f"{W}t")) for p in paragraphs]
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


def _table_rows(tbl) -> list[list[str]]:
    rows = []
    for tr in tbl.findall(f"{W}tr"):
        cells: list[str] = []
        for tc in tr.findall(f"{W}tc"):
            span = tc.find(f"{W}tcPr/{W}gridSpan")
            cells.append(_text(tc))
            if span is not None:  # 横向合并：后面补空格子，列才对得上
                cells += [""] * (int(span.get(f"{W}val", "1")) - 1)
        rows.append(cells)
    return rows


def table_label(table: DocTable) -> str:
    """预览里当“工作表名”用。"""
    return f"Table {table.number}"


# ---------- 找清单表、读数量 ----------


def is_inventory(table: DocTable) -> bool:
    if not table.rows or len(table.rows[0]) < 4:
        return False
    head = [c.lower() for c in table.rows[0]]
    return (
        head[0] == "process"
        and bool(head[1])
        and head[2].startswith("quantity")
        and head[3].startswith("unit")
    )


def stage_name(heading: str) -> str:
    """“LCA of TES-B … – Mechanical Process” → “Mechanical Process”。"""
    if not heading:
        return DEFAULT_STAGE
    return DASHES.split(heading)[-1].strip() or DEFAULT_STAGE


@dataclass
class Quantity:
    value: float | None  # None = 不是活动（跳过）
    note: str = ""  # 并进活动名的括号说明，如 “recycled water”
    warning: str = ""  # 给研究员看的说明（取了中间值、上限，或为什么跳过）


def parse_quantity(text: str) -> Quantity:
    t = text.strip()
    if not t or t.upper() in {"N/A", "NA", "-", "–"}:
        return Quantity(None, warning="no quantity given")
    if ABOUT_ZERO.match(t):
        return Quantity(None, warning=f"quantity is about zero ('{t}')")
    note = ""
    m = re.match(rf"^({NUMBER})\s*\(([^)]*)\)$", t)  # 6000 (recycled water)
    if m:
        t, note = m.group(1), m.group(2).strip()
    m = re.match(rf"^({NUMBER})\s*[-–]\s*({NUMBER})$", t)  # 1294-1400
    if m:
        low, high = _num(m.group(1)), _num(m.group(2))
        mid = (low + high) / 2
        return Quantity(
            mid, note, f"range '{text.strip()}' – the midpoint {mid:g} is used"
        )
    m = re.match(rf"^[<≤]\s*({NUMBER})$", t)  # <3000
    if m:
        value = _num(m.group(1))
        return Quantity(
            value, note, f"'{text.strip()}' – the upper bound {value:g} is used"
        )
    if re.fullmatch(NUMBER, t):
        value = _num(t)
        if value == 0:
            return Quantity(None, warning="quantity is 0")
        return Quantity(value, note)
    return Quantity(None, warning=f"'{text.strip()}' is not a quantity")


def _num(text: str) -> float:
    return float(text.replace(",", ""))


def flow_key(name: str) -> str:
    """比较中间流用：去掉括号说明、小写、空白归一。"""
    return re.sub(r"\s+", " ", re.sub(r"\([^)]*\)", "", name)).strip().lower()


# ---------- 抽取 ----------


@dataclass
class _Row:
    table: int
    row: int  # 表里的行号（表头 = 1）
    stage: str
    process: str
    direction: str  # "input" / "output"
    name: str
    unit: str
    quantity: float
    used: bool = False  # 已作为中间流连成链（不算活动）


def extract_report(data: bytes) -> MatrixExtraction:
    """读出报告里所有清单表的活动和过程链。一张清单表都没有 → 422 no_inventory_tables。"""
    tables = read_docx_tables(data)
    inventory = [t for t in tables if is_inventory(t)]
    result = MatrixExtraction(sheet="", header_row=1, stages=[], layout=REPORT_TABLES)
    rows: list[_Row] = []
    used_tables = []
    for t in inventory:
        process = t.rows[0][1].strip()
        label = table_label(t)
        if process.lower() in SUMMARY_NAMES:
            result.warnings.append(
                f"{label} ('{process}') looks like a summary of the other tables and was not imported."
            )
            continue
        stage = stage_name(t.heading)
        if stage not in result.stages:
            result.stages.append(stage)
        used_tables.append(t.number)
        direction = ""
        for n, cells in enumerate(t.rows[1:], start=2):
            cells = cells + [""] * (4 - len(cells))
            first, name, qty, unit = (c.strip() for c in cells[:4])
            if first:  # Inputs / Outputs / Outputs or intermediate，往下沿用
                low = first.lower()
                direction = (
                    "input"
                    if low.startswith("input")
                    else "output"
                    if low.startswith("output")
                    else direction
                )
            if not name:
                continue
            where = f"{label} row {n} ('{name}')"
            if not direction:
                result.warnings.append(f"{where}: no Inputs / Outputs label, skipped.")
                continue
            q = parse_quantity(qty)
            if q.value is None:
                result.empty_rows.append(n)
                result.warnings.append(f"{where}: {q.warning}, skipped.")
                continue
            if q.warning:  # 取了中间值或上限：数量是估的，挂到这条活动上（FR-16）
                result.warnings.append(f"{where}: {q.warning}.")
                result.issues.append(
                    Issue(n, "estimated_quantity", f"{label}: {q.warning}.", process)
                )
            if not unit:
                result.warnings.append(f"{where}: no unit given.")
            full_name = f"{name} ({q.note})" if q.note else name
            rows.append(
                _Row(t.number, n, stage, process, direction, full_name, unit, q.value)
            )
    if not rows and not used_tables:
        raise MatrixExtractError(
            "no_inventory_tables",
            "No inventory tables found: an inventory table starts with the header "
            "'Process | <process name> | Quantity | Unit'.",
        )
    result.sheet = _describe(used_tables)
    _link_intermediates(rows, result)
    for r in rows:
        if r.used:
            continue
        result.flows.append(
            ExtractedFlow(
                source_row=r.row,
                name=r.name,
                unit=r.unit,
                flow_type=r.direction,
                stage=r.stage,
                quantity=r.quantity,
                raw_value=r.quantity,
                process=r.process,
            )
        )
    return result


def _describe(numbers: list[int]) -> str:
    """[2, 3, 4, 17, 18] → “Tables 2–4, 17–18”（导入结果里显示读了哪些表）。"""
    if not numbers:
        return "no tables"
    groups: list[list[int]] = []
    for n in numbers:
        if groups and n == groups[-1][-1] + 1:
            groups[-1].append(n)
        else:
            groups.append([n])
    parts = [f"{g[0]}" if len(g) == 1 else f"{g[0]}–{g[-1]}" for g in groups]
    return ("Table " if len(numbers) == 1 else "Tables ") + ", ".join(parts)


def _link_intermediates(rows: list[_Row], result: MatrixExtraction) -> None:
    """把中间流连成链：先按名字，再按“下一张表的第一个投入 = 上一张表某个产出的数量和单位”。"""
    outputs = [r for r in rows if r.direction == "output"]
    inputs = [r for r in rows if r.direction == "input"]

    def link(out: _Row, inp: _Row) -> None:
        out.used = inp.used = True
        result.links.append(
            StageLink(
                source_row=inp.row,
                flow_name=out.name,
                unit=out.unit,
                from_stage=out.stage,
                to_stage=inp.stage,
                amount=inp.quantity,
                from_process=out.process,
                to_process=inp.process,
            )
        )

    # 1. 同名（同一阶段里；一个产出可以流向几个过程）
    for inp in inputs:
        match = next(
            (
                o
                for o in outputs
                if o.stage == inp.stage
                and o.table != inp.table
                and flow_key(o.name) == flow_key(inp.name)
                and o.unit.lower() == inp.unit.lower()
            ),
            None,
        )
        if match:
            link(match, inp)

    # 2. 名字不同：这张表的第一个投入 vs 上一张清单表的产出，数量和单位都相同
    table_order = sorted({r.table for r in rows})
    for inp in inputs:
        if inp.used:
            continue
        first_input = min(
            (r.row for r in inputs if r.table == inp.table), default=inp.row
        )
        index = table_order.index(inp.table)
        if inp.row != first_input or index == 0:
            continue
        previous = table_order[index - 1]
        match = next(
            (
                o
                for o in outputs
                if o.table == previous
                and not o.used
                and o.stage == inp.stage
                and o.unit.lower() == inp.unit.lower()
                and abs(o.quantity - inp.quantity) <= 1e-9 * max(1.0, o.quantity)
            ),
            None,
        )
        if match:
            link(match, inp)
            result.warnings.append(
                f"'{match.name}' ({match.process}) was linked to '{inp.name}' ({inp.process}) "
                "because the quantity and unit are the same; check that they are the same flow."
            )
