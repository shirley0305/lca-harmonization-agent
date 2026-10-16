"""从专家 Matrix 的 ISO 技术矩阵里抽取活动（#7，第一种版式：清洁 / 安保服务的 Matrix）。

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
- 读到 “Further Analysis” 停止

只做“读出来”：不改单位、不分类别、不匹配因子（这些是 #7 / #8 的后续步骤）。
用 dataclass 而不是 pydantic：这一层不依赖 Web 框架，脚本也能直接用。
"""

import io
import zipfile
from dataclasses import dataclass, field

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

FLOW_TYPES = {"input", "output", "intermediate"}
END_MARKERS = ("scaling factor", "matrix b")  # 从这一行开始往下不是清单
LIST_END = "further analysis"  # 第二种版式：汇总表从这里开始
ISO_MATRIX, ACTIVITY_LIST = "iso_matrix", "activity_list"  # 两种版式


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


@dataclass
class ReferenceFlow:
    source_row: int
    name: str
    unit: str  # 功能单位的单位，如 m2*man-day
    # 每 1 单位最终服务对应多少功能单位（Conversion 列的值）；没有 Conversion 列时为 None
    conversion_factor: float | None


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


def extract_matrix(data: bytes, sheet: str | None = None) -> MatrixExtraction:
    """读出 Matrix 文件里 ISO 表的活动、阶段链和参考流。

    sheet 为 None 时自动找名字以 “ISO” 结尾的工作表。
    """
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except (InvalidFileException, zipfile.BadZipFile, KeyError, OSError) as e:
        raise MatrixExtractError(
            "unreadable_file", "The file could not be read as an Excel workbook."
        ) from e
    try:
        name = sheet or _find_iso_sheet(wb.sheetnames)
        if name not in wb.sheetnames:
            raise MatrixExtractError("sheet_not_found", f"Sheet '{name}' not found.")
        # 只需要表头左边几十列和清单区域：ISO 表有 280 列，后面是每个 flow 自己的一列
        rows = [list(r) for r in wb[name].iter_rows(values_only=True)]
    finally:
        wb.close()
    return _parse(name, rows)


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
                result.warnings.append(
                    f"Row {excel_row} ({first}): {flow_type} has an unexpected sign "
                    f"in '{stage}' ({value})."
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


def _cell(row: list, col: int | None):
    """取一格；列不存在或这一行比较短时返回 None。"""
    return row[col] if col is not None and col < len(row) else None


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)
