"""从活动文件里抽取活动（#7、#10）。三种版式：ISO 技术矩阵、活动清单、问卷式计算表。

第一种版式：清洁 / 安保服务 Matrix 的 ISO 技术矩阵。

ISO 工作表的样子（行 = flow，列 = 过程）：

    行 1:   …            Primary Processes                     I/O Processes
    行 2:   Matrix A | Unit | Input/Output/Intermediate | FU | | 阶段1 … 阶段n | Conversion | 每个 flow 一列…
    中间流: Service (tender awarded) | unit | intermediate | 0 | | 1 | -1 | …   ← 阶段1 产出、阶段2 消耗
    参考流: Service … in m2*man-day  | m2*man-day | intermediate | 1 | | … | 换算系数
    输入:   Electricity (laptop) | kWh | input | 0 | | -1.04 | -1.04 | …   ← 负数 = 这个阶段消耗了多少
    输出:   Waste (laptop) | kg | output | 0 | | 0.0065 | …               ← 正数 = 这个阶段产生了多少
    Spare 13 …（空行）、Scaling Factor、Matrix B …（不是清单）

规则（推断自 26 个 Matrix 的结构，见 Project 文档 10）：
- 阶段列 = “Primary Processes” 下面、Conversion 之前的列；Conversion 是换算用的，不是生命周期阶段
- 每个 (flow, 阶段) 的非零值 = 一条活动；数量取绝对值，方向看 flow 类型
- 中间流在 +1 的阶段产出、在 −1 的阶段消耗 → 一条“阶段 → 阶段”的链（Process Map 用）
- FU 列为 1 的 flow = 参考流；它在 Conversion 列的值 = 每 1 单位最终服务对应多少功能单位

第二种版式（专业服务的 Matrix，如 “XX C1 (ISO)” 工作表）是**活动清单**，不是矩阵：

    行 3:   | Life Cycle Stage | | Process | Activity Data | Activity Data Amount | Unit | Emission Factor Name | 结果…
    行 4:   | 1 | Organization Level (Overhead) | Overall company level … | Total electricity consumption | 12345 | kWh | …
    行 5:   |   |                               |                         | Total water consumption       | 678   | m3  | …   ← 阶段、过程空着 = 同上
    …       Further Analysis（按人日分摊的汇总表，不是清单）

- 一行 = 一条活动；阶段、过程只写在每组第一行（Excel 合并单元格），往下沿用
- 没有中间流和 FU 行 → 没有阶段链、没有参考流；数量就是 Amount 列（都是正数），没有输入 / 输出列
- 按表头文字找列，不写死列号；“Emission Factor Name” 是专家答案，不读
- 读到 “Further Analysis” 停止；只从那张汇总表里读分摊用的两个数（10/26）：
  “Total man-days/year”（全公司一年的人日）和 “Total man-days/contract”（这份合同的人日），
  以及哪个阶段是全公司的量（和 “Total emissions/year” 同一行的阶段名）。专家在汇总表里的
  排放算式不读——系统按 份额 = 合同人日 ÷ 全公司年人日 自己算（见 app/lcia.py）

第三种版式（问卷式计算表，如 “Cleaning - Calculation.xlsx”，一个合同一张表）：

    行 12:  Life Cycle Stage | | Process | Activity Data | Input/Output/Intermediate | Conversion factor | Source |
            Quantity (provided by company) | Units | Remarks | Check | Quantity (for input into LCA Platform) | Ref Unit | EF selected
    行 13:  | Pre-engagement activities | Bidding | Laptop | Input | | 来源 | 1 | unit | …          ← 活动名所在行 = 一个“块”的开始
    行 14:  |   |   |   |   | Lifespan of the equipment | 来源 | 5 | years | …                   ← 换算系数（带来源和假设）
    行 17:  |   |   |   |   | Lifespan factor | Calculated | 0.0038 | % | … | | 0.0038 | unit   ← 算好的 flow 数量（L、M 列）
    …       Cleaning service (tender awarded) | Intermediate | … | 1 | unit                         ← 阶段末尾 / 下一阶段开头各一次

- 数量取表里已经算好的值（“Quantity (for input into LCA Platform)” 列）；导入时另外把每个数量的推算过程
  （用到的参数、来源、公式）读出来存好，研究员改参数时按原公式重算（第 6 项，11/2，见 app/derivation.py）
- 一个块里有几个数量时：有 “Total …” 行取最后一个 Total；只有一个就取它；几个又没有 Total →
  每个各算一条 flow，名字 = 活动名 + 那一行的说明（如员工通勤按出行方式分成 11 条）
- 中间流出现两次（上一阶段末尾、下一阶段开头）→ 一条链，连的是这两行所在的**过程**（这种表一个阶段里有几个过程）
- 表头上方的公司信息、“EF selected”（专家答案）都不读；没有参考流（研究员在 Goal & Scope 里填）

只做“读出来”：不改单位、不分类别、不匹配因子（这些是 #7 / #8 的后续步骤）。
用 dataclass 而不是 pydantic：这一层不依赖 Web 框架，脚本也能直接用。
"""

import io
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

FLOW_TYPES = {"input", "output", "intermediate"}
END_MARKERS = ("scaling factor", "matrix b")  # 从这一行开始往下不是清单
LIST_END = "further analysis"  # 第二种版式：汇总表从这里开始
CALC_QUANTITY = "quantity (for input into lca platform)"  # 第三种版式特有的表头
# 三种版式
ISO_MATRIX, ACTIVITY_LIST, CALCULATION_SHEET = (
    "iso_matrix",
    "activity_list",
    "calculation_sheet",
)
HEADER_SEARCH_ROWS = 30  # 表头只在前几十行里找


class MatrixExtractError(ValueError):
    """文件不是能识别的 Matrix（找不到 ISO 表、表头或阶段列）。message 给用户看。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class ExtractedFlow:
    source_row: int  # Excel 行号
    name: str
    unit: str
    flow_type: str | None  # "input" 或 "output"；活动清单版式没有这一列 → None
    stage: str
    quantity: float  # 正数
    raw_value: float  # 文件里的原始值（矩阵里输入为负）
    process: str = ""  # 所属过程；矩阵版式一个阶段 = 一个过程（= stage）


@dataclass
class StageLink:
    """中间流把两个阶段串起来：from_stage 产出 → to_stage 消耗。"""

    source_row: int
    flow_name: str
    unit: str
    from_stage: str
    to_stage: str
    amount: float
    # 计算表一个阶段里有几个过程：链连的是这两个过程；矩阵版式一个阶段 = 一个过程，为空
    from_process: str | None = None
    to_process: str | None = None


@dataclass
class ReferenceFlow:
    source_row: int
    name: str
    unit: str  # 功能单位的单位，如 m2*man-day
    # 每 1 单位最终服务对应多少功能单位（Conversion 列的值）；没有 Conversion 列时为 None
    conversion_factor: float | None


@dataclass
class Allocation:
    """活动清单的汇总表里给的分摊：stage 阶段是整个组织的量，按 amount ÷ total 分给这份研究。"""

    stage: str
    amount: float  # 这份研究的量，如合同人日
    total: float  # 整个组织的量，如全公司一年的人日
    basis: str  # 如 "man-days"


@dataclass
class Issue:
    """文件里某一行的数据问题（FR-16）：导入时挂到这一行读出来的活动上（quality_flag）。

    和 warnings 的区别：warnings 是给研究员看一次的整段说明；issue 能对应到具体的活动，
    导入后一直留在那条活动上，研究员修好或确认没问题后才消失。
    """

    source_row: int  # 和 ExtractedFlow.source_row 同一个行号
    type: str  # 见 app/data_checks.py 的 CHECKS
    message: str
    # 只挂到这个过程的活动上；为空 = 这一行读出来的所有活动（矩阵一行在几个阶段各是一条）。
    # Word 报告每张表的行号都从 1 开始，要靠过程名区分
    process: str | None = None


@dataclass
class MatrixExtraction:
    sheet: str
    header_row: int
    stages: list[str]
    flows: list[ExtractedFlow] = field(default_factory=list)
    links: list[StageLink] = field(default_factory=list)
    reference_flow: ReferenceFlow | None = None
    empty_rows: list[int] = field(
        default_factory=list
    )  # 有名字但所有阶段都是 0 的 flow
    warnings: list[str] = field(default_factory=list)
    layout: str = ISO_MATRIX
    # 按列映射读的表（column_mapping）：研究员确认的 列号 → 含义，存进 source_file.profile
    columns: dict[str, str] | None = None
    allocation: Allocation | None = None  # 只有活动清单版式（专业服务）有
    issues: list[Issue] = field(default_factory=list)  # 能对应到行的数据问题（FR-16）
    # 计算表每个数量的推算过程（第 6 项，app/derivation.py）；导入接口才读（要几秒），预览不读
    derivation: dict[str, Any] | None = None

    def flag(
        self, source_row: int, type_: str, message: str, process: str | None = None
    ) -> None:
        """记一个数据问题：同时写进 warnings（导入结果里显示一次）和 issues（留在活动上）。
        process：只挂这个过程的活动（矩阵某一个阶段写反，只挂那个阶段的那条）；None = 这一行的都挂。"""
        self.warnings.append(message)
        self.issues.append(Issue(source_row, type_, message, process))


def extract_matrix(data: bytes, sheet: str | None = None) -> MatrixExtraction:
    """读出文件里活动表的活动、阶段链和参考流（三种版式自动识别）。

    sheet = 研究员在预览里选着的工作表：它是活动表就读它；不是（如 EF 表）就照常自动找。
    自动找：名字以 “ISO” 结尾的表；没有的话找计算表（一个文件里有几张时要研究员选一张）。
    """
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except (InvalidFileException, zipfile.BadZipFile, KeyError, OSError) as e:
        raise MatrixExtractError(
            "unreadable_file", "The file could not be read as an Excel workbook."
        ) from e
    try:
        if sheet is not None and sheet not in wb.sheetnames:
            raise MatrixExtractError("sheet_not_found", f"Sheet '{sheet}' not found.")
        if sheet is not None:
            rows = _rows(wb, sheet)
            try:
                return _parse(sheet, rows)
            except MatrixExtractError:
                pass  # 选着的不是活动表：照常自动找
        try:
            name = _find_activity_sheet(wb)
        except MatrixExtractError as e:
            if sheet is not None:  # 先说清楚选着的那张为什么不行
                e.message = f"'{sheet}' is not an activity sheet. {e.message}"
                e.args = (e.message,)
            raise
        return _parse(name, _rows(wb, name))
    finally:
        wb.close()


def _rows(wb, name: str) -> list[list]:
    return [list(r) for r in wb[name].iter_rows(values_only=True)]


def default_sheet(wb) -> str | None:
    """预览一打开先显示哪张表：ISO 表 / 唯一的计算表 / 几张计算表里的第一张；都不是 → None（显示第一张）。
    11/2 用户反馈：多合同的计算表文件打开停在 “Overview”，容易忘了换表就点导入。"""
    try:
        return _find_activity_sheet(wb)
    except MatrixExtractError as e:
        if e.code != "choose_sheet":
            return None
    return next(
        name
        for name in wb.sheetnames
        if _find_calc_header(
            [
                list(r)
                for r in wb[name].iter_rows(
                    max_row=HEADER_SEARCH_ROWS, values_only=True
                )
            ]
        )
        is not None
    )


def _find_activity_sheet(wb) -> str:
    try:
        return _find_iso_sheet(wb.sheetnames)
    except MatrixExtractError:
        pass
    # 没有 ISO 表：找计算表（只看每张表的前几十行）
    calc = [
        name
        for name in wb.sheetnames
        if _find_calc_header(
            [
                list(r)
                for r in wb[name].iter_rows(
                    max_row=HEADER_SEARCH_ROWS, values_only=True
                )
            ]
        )
        is not None
    ]
    if len(calc) == 1:
        return calc[0]
    if len(calc) > 1:
        raise MatrixExtractError(
            "choose_sheet",
            f"This workbook has {len(calc)} calculation sheets (one per contract). "
            "Choose one in the sheet list, then import again.",
        )
    raise MatrixExtractError(
        "not_a_matrix",
        "No activity sheet found. Expected a sheet whose name ends with 'ISO', "
        "or a calculation sheet with a 'Quantity (for input into LCA Platform)' column.",
    )


def _find_iso_sheet(names: list[str]) -> str:
    # “Matrix (L5) ISO”（矩阵）或 “XX C1 (ISO)”（活动清单）；同文件里的 (PACT) 表不读
    candidates = [n for n in names if n.strip().upper().rstrip(")").endswith("ISO")]
    if not candidates:
        raise MatrixExtractError(
            "not_a_matrix",
            "No ISO sheet found. Expected a sheet whose name ends with 'ISO'.",
        )
    return candidates[0]


def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def _parse(sheet: str, rows: list[list]) -> MatrixExtraction:
    calc_header = _find_calc_header(
        rows
    )  # 先认计算表：它的表头里也有 Life Cycle Stage / Activity Data
    if calc_header is not None:
        return _parse_calculation_sheet(sheet, rows, calc_header)
    list_header = _find_list_header(rows)
    if list_header is not None:
        return _parse_activity_list(sheet, rows, list_header)
    header_idx = _find_header_row(rows)
    header = rows[header_idx]
    above = rows[header_idx - 1] if header_idx > 0 else []
    labels = [_text(v).lower() for v in header]

    fu_col = labels.index("fu") if "fu" in labels else None
    conv_col = labels.index("conversion") if "conversion" in labels else None
    stage_cols = _stage_columns(header, above, fu_col, conv_col)
    if not stage_cols:
        raise MatrixExtractError(
            "no_stages", "No life cycle stage columns found in the matrix header."
        )
    stages = [_text(header[c]) for c in stage_cols]
    result = MatrixExtraction(sheet=sheet, header_row=header_idx + 1, stages=stages)
    io_cols = _io_columns(header, above)

    for idx in range(header_idx + 1, len(rows)):
        row = rows[idx]
        first = _text(row[0] if row else None)
        if first.lower().startswith(END_MARKERS):
            break
        flow_type = _text(row[2] if len(row) > 2 else None).lower()
        if not first or flow_type not in FLOW_TYPES:
            continue  # 空行、“Spare 13” 这类占位行
        excel_row = idx + 1
        unit = _text(row[1])
        values = {
            stages[i]: _number(row[c] if c < len(row) else None)
            for i, c in enumerate(stage_cols)
        }
        fu = _number(row[fu_col]) if fu_col is not None and fu_col < len(row) else 0

        if fu:  # 参考流：FU 列 = 1
            conversion = _number(row[conv_col]) if conv_col is not None else None
            if result.reference_flow is not None:
                result.warnings.append(
                    f"Row {excel_row}: a second reference flow was ignored."
                )
            else:
                result.reference_flow = ReferenceFlow(
                    excel_row, first, unit, conversion or None
                )
            continue

        if flow_type == "intermediate":
            _add_link(result, excel_row, first, unit, values)
            continue

        nonzero = {s: v for s, v in values.items() if v}
        if not nonzero:
            result.empty_rows.append(excel_row)
            continue
        for stage, value in nonzero.items():
            expected_negative = flow_type == "input"
            if (value < 0) != expected_negative:
                result.flag(
                    excel_row,
                    "sign",
                    f"Row {excel_row} ({first}): {flow_type} has an unexpected sign "
                    f"in '{stage}' ({value}).",
                    process=stage,
                )
            result.flows.append(
                ExtractedFlow(
                    source_row=excel_row,
                    name=first,
                    unit=unit,
                    flow_type=flow_type,
                    stage=stage,
                    quantity=abs(value),
                    raw_value=value,
                    process=stage,
                )
            )
        _check_io_column(result, row, excel_row, first, flow_type, io_cols)

    if result.reference_flow is None:
        result.warnings.append("No reference flow (FU = 1) found.")
    return result


def _find_header_row(rows: list[list]) -> int:
    """表头行：第 1 列以 “Matrix” 开头、第 2 列是 “Unit”。只在前 20 行里找。"""
    for idx, row in enumerate(rows[:20]):
        if (
            len(row) > 2
            and _text(row[0]).lower().startswith("matrix")
            and _text(row[1]).lower() == "unit"
        ):
            return idx
    raise MatrixExtractError(
        "no_header",
        "Matrix header not found (expected 'Matrix …' and 'Unit' in the first columns, "
        "or 'Life Cycle Stage' and 'Activity Data').",
    )


def _stage_columns(header, above, fu_col, conv_col) -> list[int]:
    """阶段列：上一行写着 “Primary Processes” 的那一列起，到 Conversion（或 “I/O Processes”）之前。"""
    above_labels = [_text(v).lower() for v in above]
    start = (
        above_labels.index("primary processes")
        if "primary processes" in above_labels
        else (fu_col + 1 if fu_col is not None else 3)
    )
    if conv_col is not None:
        end = conv_col
    elif "i/o processes" in above_labels:
        end = above_labels.index("i/o processes")
    else:
        end = len(header)
    return [c for c in range(start, end) if _text(header[c])]


def _io_columns(header, above) -> dict[str, int]:
    """“I/O Processes” 下面每个 flow 自己的一列：flow 名（小写）→ 列号。没有这部分时为空。"""
    above_labels = [_text(v).lower() for v in above]
    if "i/o processes" not in above_labels:
        return {}
    start = above_labels.index("i/o processes")
    cols: dict[str, int] = {}
    for c in range(start, len(header)):
        name = _text(header[c]).lower()
        if name and name not in cols:
            cols[name] = c
    return cols


def _check_io_column(result, row, excel_row, name, flow_type, io_cols) -> None:
    """flow 在自己的 I/O 列上：输入应为正（+1）、输出应为负（−1）。

    依据（11/2 用 21 个清洁 / 安保 Matrix 核对）：1,753 个输入全是正；输出 354 个负、11 个正——
    这 11 个就是专家矩阵里写反的行（其中 4 个让专家总量偏低，见 Project 文档 10）。
    """
    col = io_cols.get(name.lower())
    if col is None or col >= len(row):
        return
    value = _number(row[col])
    if not value or (value > 0) == (flow_type == "input"):
        return
    result.flag(
        excel_row,
        "sign",
        f"Row {excel_row} ({name}): the {flow_type}'s own I/O column is {value:g}; "
        f"an {flow_type} is expected to be {'positive' if flow_type == 'input' else 'negative'} there.",
    )


def _number(value) -> float:
    if value is None or value == "":
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0  # 公式错误（#REF! 等）当作没有数值


def _add_link(result: MatrixExtraction, row: int, name: str, unit: str, values):
    producers = [s for s, v in values.items() if v > 0]
    consumers = [s for s, v in values.items() if v < 0]
    if len(producers) == 1 and len(consumers) == 1:
        result.links.append(
            StageLink(
                source_row=row,
                flow_name=name,
                unit=unit,
                from_stage=producers[0],
                to_stage=consumers[0],
                amount=values[producers[0]],
            )
        )
    elif producers and not consumers:
        pass  # 最后一个阶段的产出，进入 Conversion 列（不是阶段）——正常情况
    elif producers or consumers:
        result.warnings.append(
            f"Row {row} ({name}): intermediate flow does not link exactly two stages."
        )


# ---------- 第二种版式：活动清单（专业服务） ----------


def _find_list_header(rows: list[list]) -> int | None:
    """表头行：同一行里有 “Life Cycle Stage” 和 “Activity Data”。只在前 20 行里找。"""
    for idx, row in enumerate(rows[:20]):
        labels = {_text(v).lower() for v in row}
        if "life cycle stage" in labels and "activity data" in labels:
            return idx
    return None


def _parse_activity_list(
    sheet: str, rows: list[list], header_idx: int
) -> MatrixExtraction:
    labels = [_text(v).lower() for v in rows[header_idx]]
    c_stage = labels.index("life cycle stage")
    c_name = labels.index("activity data")
    c_process = labels.index("process") if "process" in labels else None
    c_amount = (
        labels.index("activity data amount")
        if "activity data amount" in labels
        else c_name + 1
    )
    # 单位：数量列之后的第一个 “Unit”（后面结果区还有一个 Unit 列）
    c_unit = next(
        (i for i in range(c_amount + 1, len(labels)) if labels[i] == "unit"), None
    )
    # 阶段名可能在表头那一列，也可能在它右边（左边一格是阶段编号 1、2…）
    stage_cols = range(c_stage, c_process if c_process is not None else c_name)

    result = MatrixExtraction(
        sheet=sheet, header_row=header_idx + 1, stages=[], layout=ACTIVITY_LIST
    )
    stage = process = ""
    for idx in range(header_idx + 1, len(rows)):
        row = rows[idx]
        if any(_text(v).lower() == LIST_END for v in row):
            _read_allocation(rows[idx:], idx + 1, result)
            break
        new_stage = next(
            (
                _text(_cell(row, c))
                for c in stage_cols
                if _text(_cell(row, c)) and not _is_number(_cell(row, c))
            ),
            "",
        )
        if new_stage:  # 合并单元格：只有每组第一行有值，往下沿用
            stage = new_stage
            if stage not in result.stages:
                result.stages.append(stage)
        if _text(_cell(row, c_process)):
            process = _text(_cell(row, c_process))
        name = _text(_cell(row, c_name))
        if not name or not stage:
            continue
        excel_row = idx + 1
        value = _number(_cell(row, c_amount))
        if not value:
            result.empty_rows.append(excel_row)
            continue
        unit = _text(_cell(row, c_unit))
        if unit.startswith("#"):  # #REF! 等公式错误
            result.warnings.append(
                f"Row {excel_row} ({name}): the unit is a broken formula ({unit})."
            )
            unit = ""
        if value < 0:
            result.warnings.append(
                f"Row {excel_row} ({name}): negative amount ({value})."
            )
        result.flows.append(
            ExtractedFlow(
                source_row=excel_row,
                name=name,
                unit=unit,
                flow_type=None,
                stage=stage,
                quantity=abs(value),
                raw_value=value,
                process=process or stage,
            )
        )
    if not result.stages:
        raise MatrixExtractError(
            "no_stages", "No life cycle stages found in the activity list."
        )
    return result


_TOTAL_PER = re.compile(r"total\s+(.+?)\s*/\s*(year|contract)")


def _read_allocation(rows: list[list], first_row: int, result: MatrixExtraction):
    """从 Further Analysis 汇总表读分摊：每个数取标签右边第一个数字。读不全时给警告、不分摊。"""
    # "year" / "contract" → (basis, 值, Excel 行号)
    values: dict[str, tuple[str, float | None, int]] = {}
    stage = None
    for offset, row in enumerate(rows):
        for col, cell in enumerate(row):
            label = _text(cell).lower()
            m = _TOTAL_PER.fullmatch(label)
            if not m:
                continue
            basis, per = m.groups()
            if basis == "emissions":
                if per == "year" and stage is None:  # 这一行左边的阶段名 = 全组织的阶段
                    stage = next(
                        (
                            s
                            for s in result.stages
                            if any(_text(v).lower() == s.lower() for v in row[:col])
                        ),
                        None,
                    )
                continue
            number = next((v for v in row[col + 1 :] if _is_number(v)), None)
            values.setdefault(per, (basis, number, first_row + offset))
            if number is None:
                result.warnings.append(
                    f"Row {first_row + offset} ({_text(cell)}): no number found"
                    " for the allocation."
                )
    if not values:
        return
    year, contract = values.get("year"), values.get("contract")
    if stage is None:  # 汇总表没写阶段名：只有一个阶段名里有 organi(s/z)ation 时用它
        named = [s for s in result.stages if "organi" in s.lower()]
        stage = named[0] if len(named) == 1 else None
    if (
        stage is None
        or not year
        or not contract
        or year[1] is None
        or contract[1] is None
        or year[1] <= 0
        or contract[1] < 0
    ):
        result.warnings.append(
            "The Further Analysis table has an allocation, but it could not be read"
            " completely; organisation-level totals are not allocated."
        )
        return
    result.allocation = Allocation(
        stage=stage, amount=float(contract[1]), total=float(year[1]), basis=year[0]
    )
    # 合同人日也就是“1 份合同 = 多少个功能单位（人日）”：和矩阵版式的 Conversion 列同一个意思，
    # Goal & Scope 页据此提示参考流数量
    if result.reference_flow is None:
        result.reference_flow = ReferenceFlow(
            source_row=contract[2],
            name=f"Total {contract[0]} per contract",
            unit=contract[0],
            conversion_factor=float(contract[1]),
        )


def _cell(row: list, col: int | None):
    """取一格；列不存在或这一行比较短时返回 None。"""
    return row[col] if col is not None and col < len(row) else None


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# ---------- 第三种版式：问卷式计算表 ----------


def _find_calc_header(rows: list[list]) -> int | None:
    """表头行：同一行里有 “Life Cycle Stage”、“Activity Data” 和 “Quantity (for input into LCA Platform)”。"""
    for idx, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
        labels = {_text(v).lower() for v in row}
        if {"life cycle stage", "activity data", CALC_QUANTITY} <= labels:
            return idx
    return None


@dataclass
class _Block:
    """计算表的一个块：从写着活动名的那一行开始，到下一个活动名之前。"""

    row: int
    name: str
    io: str
    stage: str
    process: str
    # 块里每个算好的数量：(Excel 行号, 那一行的说明, 数量, 单位)
    quantities: list[tuple[int, str, float, str]] = field(default_factory=list)


def _parse_calculation_sheet(
    sheet: str, rows: list[list], header_idx: int
) -> MatrixExtraction:
    labels = [_text(v).lower() for v in rows[header_idx]]

    def col(predicate) -> int | None:
        return next((i for i, label in enumerate(labels) if predicate(label)), None)

    c_stage = labels.index("life cycle stage")
    c_name = labels.index("activity data")
    c_process = col(lambda v: v == "process")
    c_io = col(lambda v: v.startswith("input/output"))
    c_label = col(lambda v: v == "conversion factor")
    c_quantity = labels.index(CALC_QUANTITY)
    c_unit = col(lambda v: v.startswith("ref unit"))
    # “Life Cycle Stage” 那一列放阶段编号（1、2…），阶段名在它右边；那一列里的文字不当阶段名
    # （真实文件里出现过误敲的 “un”，会变成一个假阶段）
    end = c_process if c_process is not None else c_name
    stage_cols = range(c_stage + 1, end) if end - c_stage > 1 else range(c_stage, end)
    number_col = c_stage if end - c_stage > 1 else None

    result = MatrixExtraction(
        sheet=sheet, header_row=header_idx + 1, stages=[], layout=CALCULATION_SHEET
    )
    blocks: list[_Block] = []
    current: _Block | None = None
    stage = process = ""
    for idx in range(header_idx + 1, len(rows)):
        row = rows[idx]
        new_stage = next(
            (
                _text(_cell(row, c))
                for c in stage_cols
                if _text(_cell(row, c)) and not _is_number(_cell(row, c))
            ),
            "",
        )
        if new_stage:  # 合并单元格：只有每组第一行有值，往下沿用
            stage = new_stage
            if stage not in result.stages:
                result.stages.append(stage)
        stray = _cell(row, number_col)
        if _text(stray) and not _is_number(stray):
            result.warnings.append(
                f"Row {idx + 1}: unexpected text '{_text(stray)}' in the stage number "
                "column was ignored."
            )
        if _text(_cell(row, c_process)):
            process = _text(_cell(row, c_process))
        name = _text(_cell(row, c_name))
        io_text = _text(_cell(row, c_io)).lower()
        if name and stage:
            current = _Block(idx + 1, name, io_text, stage, process or stage)
            blocks.append(current)
        if current is None:
            continue
        if io_text and not current.io:
            current.io = io_text
        quantity = _cell(row, c_quantity)
        if _is_number(quantity):
            current.quantities.append(
                (
                    idx + 1,
                    _text(_cell(row, c_label)),
                    float(quantity),
                    _text(_cell(row, c_unit)),
                )
            )

    first_seen: dict[str, _Block] = {}  # 中间流第一次出现的块（上一阶段末尾）
    for block in blocks:
        if block.io.startswith("intermediate"):
            _link_calculation_blocks(result, first_seen, block)
            continue
        if not block.quantities:
            continue  # 说明行（如 “List of all equipment procured”），没有算好的数量
        flow_type = next(
            (t for t in ("input", "output") if block.io.startswith(t)), None
        )
        draft = block.name.startswith("(")
        if draft:
            result.warnings.append(
                f"Row {block.row} ({block.name}): the name in brackets looks like a draft "
                "note; check whether it belongs in the inventory."
            )
        for excel_row, name, value, unit in _pick_quantities(block):
            if not value:
                result.empty_rows.append(excel_row)
                continue
            if draft:  # 提示已经写过一次；问题挂到这个块读出来的每条 flow 上
                result.issues.append(
                    Issue(
                        excel_row,
                        "draft_row",
                        f"Row {block.row}: the name in brackets looks like a draft note.",
                    )
                )
            if value < 0:
                result.flag(
                    excel_row,
                    "sign",
                    f"Row {excel_row} ({name}): negative quantity ({value}).",
                )
            result.flows.append(
                ExtractedFlow(
                    source_row=excel_row,
                    name=name,
                    unit=unit,
                    flow_type=flow_type,
                    stage=block.stage,
                    quantity=abs(value),
                    raw_value=value,
                    process=block.process,
                )
            )
    if not result.stages:
        raise MatrixExtractError(
            "no_stages", "No life cycle stages found in the calculation sheet."
        )
    for block in first_seen.values():  # 只出现一次的中间流：最后一个阶段的产出是正常的
        if block.stage != result.stages[-1]:
            result.warnings.append(
                f"Row {block.row} ({block.name}): this intermediate flow appears only once, "
                f"so '{block.stage}' is not linked to the next stage."
            )
    return result


def _pick_quantities(block: _Block) -> list[tuple[int, str, float, str]]:
    """块里哪些数量是 flow：(行号, flow 名字, 数量, 单位)。"""
    totals = [q for q in block.quantities if q[1].lower().startswith("total")]
    if totals:  # 前面几行是零件，Total 行才是这个 flow
        row, _, value, unit = totals[-1]
        return [(row, block.name, value, unit)]
    if len(block.quantities) == 1:
        row, _, value, unit = block.quantities[0]
        return [(row, block.name, value, unit)]
    # 几个数量又没有合计：每个各是一条 flow（如通勤按出行方式分开）
    return [
        (
            row,
            f"{block.name} - {label}" if label else f"{block.name} (row {row})",
            value,
            unit,
        )
        for row, label, value, unit in block.quantities
    ]


def _link_calculation_blocks(
    result: MatrixExtraction, first_seen: dict[str, _Block], block: _Block
) -> None:
    """同一个中间流第二次出现在另一个阶段 → 一条链（上一次所在的过程 → 这一次所在的过程）。"""
    key = block.name.lower()
    earlier = first_seen.get(key)
    if earlier is None or earlier.stage == block.stage:
        first_seen[key] = block
        return
    amount = block.quantities[-1][2] if block.quantities else 1.0
    unit = block.quantities[-1][3] if block.quantities else ""
    result.links.append(
        StageLink(
            source_row=block.row,
            flow_name=block.name,
            unit=unit,
            from_stage=earlier.stage,
            to_stage=block.stage,
            amount=amount,
            from_process=earlier.process,
            to_process=block.process,
        )
    )
    del first_seen[key]
