"""上传文件的原样预览（#6，FR-02）。

只做一件事：把 Excel / CSV / Word 报告的前 N 行原样读出来给研究员看，不猜表头、不解释列的含义
（找表头、给列定含义是 #7 的事）。

为什么写成一个“纯函数”而不是直接写在接口里：
- 输入是文件内容（bytes），输出是预览数据，不碰网络、不碰数据库 → 测试只需要喂一段 bytes
- 以后 #7 的抽取、命令行脚本也能直接调用
类比 Spring：这里相当于 Service，接口（Controller）只负责收文件、调用它、返回结果。
"""

import csv
import io
import zipfile
from datetime import date, datetime, time
from pathlib import PurePath

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import BaseModel

SUPPORTED = {".xlsx", ".csv", ".docx"}
UNSUPPORTED_HINT = "Upload .xlsx, .csv or .docx."

# 单元格的值：数字、文字或空
Cell = str | int | float | bool | None


class PreviewRow(BaseModel):
    row_number: int  # 在原文件里的行号（从 1 开始，和 Excel 左边的行号一致）
    cells: list[Cell]


class FilePreview(BaseModel):
    filename: str
    file_type: str  # "xlsx"、"csv" 或 "docx"
    # Excel 的全部工作表名；CSV 只有一个，叫 "csv"；Word 报告的每张表当一张“工作表”：Table 1、Table 2…（S3）
    sheets: list[str]
    sheet: str  # 本次预览的是哪一张
    n_cols: int  # 预览里的列数（去掉右边全空的列）
    rows: list[PreviewRow]
    truncated_rows: bool  # 文件还有更多行没显示
    truncated_cols: bool  # 文件还有更多列没显示


class FilePreviewError(ValueError):
    """文件不能预览：格式不支持、文件损坏、工作表不存在等。

    code 给程序判断用（前端可按它显示不同提示），message 直接给用户看。
    """

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def preview_file(
    data: bytes,
    filename: str,
    sheet: str | None = None,
    max_rows: int = 50,
    max_cols: int = 60,
) -> FilePreview:
    """读出文件前 max_rows 行、前 max_cols 列。

    sheet 为 None 时预览活动表（专家的 ISO 表或计算表，几张计算表时第一张），不是专家版式就第一张工作表
    （Word 报告：第一张清单表，没有就第一张表）。
    """
    suffix = PurePath(filename).suffix.lower()
    if suffix not in SUPPORTED:
        raise FilePreviewError(
            "unsupported_file_type",
            f"Unsupported file type '{suffix or filename}'. {UNSUPPORTED_HINT}",
        )

    if suffix == ".docx":
        sheets, chosen, raw_rows, more_rows = _read_docx(data, sheet, max_rows)
    elif suffix == ".csv":
        sheets = ["csv"]
        if sheet not in (None, "csv"):
            raise FilePreviewError(
                "sheet_not_found",
                f"Sheet '{sheet}' not found. A CSV file has one sheet.",
            )
        raw_rows, more_rows = _read_csv(data, max_rows)
        chosen = "csv"
    else:
        sheets, chosen, raw_rows, more_rows = _read_xlsx(data, sheet, max_rows)

    # 去掉右边全空的列，再按 max_cols 截断
    width = max((_last_filled(r) for _, r in raw_rows), default=0)
    n_cols = min(width, max_cols)
    rows = [
        PreviewRow(row_number=n, cells=[_clean(v) for v in _pad(r, n_cols)])
        for n, r in raw_rows
    ]
    return FilePreview(
        filename=filename,
        file_type=suffix[1:],
        sheets=sheets,
        sheet=chosen,
        n_cols=n_cols,
        rows=rows,
        truncated_rows=more_rows,
        truncated_cols=width > max_cols,
    )


def read_rows(
    data: bytes, filename: str, sheet: str | None = None
) -> tuple[str, list[list]]:
    """读整张表（列映射导入用，#7 ①）：返回 (工作表名, 每行的值)。CSV 的工作表名是 “csv”；
    Word 报告读选着的那张表（不是清单表、格式不规则的表也能按列映射导入）。"""
    suffix = PurePath(filename).suffix.lower()
    if suffix not in SUPPORTED:
        raise FilePreviewError(
            "unsupported_file_type",
            f"Unsupported file type '{suffix or filename}'. {UNSUPPORTED_HINT}",
        )
    if suffix == ".docx":
        _, chosen, raw, _ = _read_docx(data, sheet, None)
    elif suffix == ".csv":
        raw, _ = _read_csv(data, None)
        chosen = "csv"
    else:
        _, chosen, raw, _ = _read_xlsx(data, sheet, None)
    return chosen, [[_clean(v) for v in r] for _, r in raw]


def _read_xlsx(data: bytes, sheet: str | None, max_rows: int | None):
    try:
        # read_only：边读边丢，不把整个文件装进内存（导师的 Matrix 每个约 33 MB）
        # data_only：公式单元格取 Excel 上次保存时算好的值，而不是公式文字
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except (InvalidFileException, zipfile.BadZipFile, KeyError, OSError) as e:
        raise FilePreviewError(
            "unreadable_file", "The file could not be read as an Excel workbook."
        ) from e
    try:
        sheets = wb.sheetnames
        if sheet is None:
            # 没指定：先显示活动表（专家的 ISO 表 / 计算表），不是专家版式就第一张
            from app.matrix_extract import (
                default_sheet,
            )  # 这里才用到；避免两个模块互相导入

            chosen = default_sheet(wb) or sheets[0]
        else:
            chosen = sheet
        if chosen not in sheets:
            raise FilePreviewError("sheet_not_found", f"Sheet '{chosen}' not found.")
        rows = []
        more = False
        for n, values in enumerate(wb[chosen].iter_rows(values_only=True), start=1):
            if max_rows is not None and n > max_rows:
                more = True
                break
            rows.append((n, list(values)))
        return sheets, chosen, rows, more
    finally:
        wb.close()


def _read_docx(data: bytes, sheet: str | None, max_rows: int | None):
    """Word 报告：每张表当一张“工作表”（S3，见 app/report_extract.py）。"""
    from app.matrix_extract import MatrixExtractError
    from app.report_extract import is_inventory, read_docx_tables, table_label

    try:
        tables = read_docx_tables(data)
    except MatrixExtractError as e:
        raise FilePreviewError(e.code, e.message) from e
    if not tables:
        raise FilePreviewError("no_tables", "The Word document has no tables.")
    labels = [table_label(t) for t in tables]
    if sheet is None:
        first = next((t for t in tables if is_inventory(t)), tables[0])
        sheet = table_label(first)
    if sheet not in labels:
        raise FilePreviewError("sheet_not_found", f"Sheet '{sheet}' not found.")
    rows = tables[labels.index(sheet)].rows
    more = max_rows is not None and len(rows) > max_rows
    shown = rows[:max_rows] if max_rows is not None else rows
    return labels, sheet, [(n, list(r)) for n, r in enumerate(shown, start=1)], more


def _read_csv(data: bytes, max_rows: int | None):
    # Excel 存的 CSV 常带 BOM（utf-8-sig）；读不了再按 Windows 西文编码试
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover - cp1252 几乎能解任何字节
        raise FilePreviewError(
            "unreadable_file", "The CSV file encoding is not supported."
        )
    rows = []
    more = False
    for n, values in enumerate(csv.reader(io.StringIO(text)), start=1):
        if max_rows is not None and n > max_rows:
            more = True
            break
        rows.append((n, values))
    return rows, more


def _last_filled(values: list) -> int:
    """这一行最后一个非空单元格是第几列（全空返回 0）。"""
    for i in range(len(values), 0, -1):
        v = values[i - 1]
        if v is not None and v != "":
            return i
    return 0


def _pad(values: list, n: int) -> list:
    return (values + [None] * n)[:n]


def _clean(v) -> Cell:
    """把单元格变成能放进 JSON 的值：空字符串当作空，日期变成文字。"""
    if v == "":
        return None
    if isinstance(v, (datetime, date, time)):
        return v.isoformat()
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    return str(v)
