"""测试上传文件预览（#6）：测试文件在测试里现场生成，不含任何真实数据。"""

import io
from datetime import date

import pytest
from openpyxl import Workbook

from app.file_preview import FilePreviewError, preview_file


def make_xlsx(sheets: dict[str, list[list]]) -> bytes:
    """按 {工作表名: 行列表} 生成一个 Excel 文件，返回它的 bytes。"""
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# 模拟 Matrix 的样子：上面几行是说明，表头在第 3 行
MATRIX_LIKE = [
    ["Activity list (sample)"],
    [],
    ["Activity", "Amount", "Unit", "Stage"],
    ["Electricity", 1200, "kWh", "Operations"],
    ["Paper", 2.5, "kg", "Pre-engagement"],
]


def test_xlsx_preview_keeps_rows_as_they_are():
    data = make_xlsx({"Inventory": MATRIX_LIKE, "Notes": [["n/a"]]})
    p = preview_file(data, "sample.xlsx")

    assert p.file_type == "xlsx"
    assert p.sheets == ["Inventory", "Notes"]
    assert p.sheet == "Inventory"  # 默认第一张
    assert p.n_cols == 4
    assert [r.row_number for r in p.rows] == [1, 2, 3, 4, 5]
    assert p.rows[1].cells == [None, None, None, None]  # 空行也保留，行号才对得上
    assert p.rows[3].cells == ["Electricity", 1200, "kWh", "Operations"]
    assert not p.truncated_rows and not p.truncated_cols


def test_xlsx_choose_another_sheet():
    data = make_xlsx({"Inventory": MATRIX_LIKE, "Notes": [["n/a"]]})
    p = preview_file(data, "sample.xlsx", sheet="Notes")
    assert p.sheet == "Notes"
    assert p.rows[0].cells == ["n/a"]


def test_xlsx_formula_shows_saved_value_not_formula():
    # openpyxl 自己写的公式没有“上次计算的值”，所以读出来是空；
    # 真实 Excel 文件里保存过的公式会读到数值（data_only=True）。这里只确认不会把公式文字当数据。
    data = make_xlsx({"S": [["a", "=1+1"]]})
    p = preview_file(data, "f.xlsx")
    assert "=1+1" not in p.rows[0].cells


def test_dates_become_text():
    data = make_xlsx({"S": [["start", date(2024, 6, 1)]]})
    p = preview_file(data, "d.xlsx")
    assert p.rows[0].cells == ["start", "2024-06-01T00:00:00"]


def test_rows_and_columns_are_capped():
    rows = [[f"r{i}c{j}" for j in range(10)] for i in range(80)]
    p = preview_file(make_xlsx({"S": rows}), "big.xlsx", max_rows=50, max_cols=6)
    assert len(p.rows) == 50 and p.truncated_rows
    assert p.n_cols == 6 and p.truncated_cols
    assert len(p.rows[0].cells) == 6


def test_csv_preview_with_bom_and_blank_cells():
    data = "﻿Activity,Amount,Unit\nWater,3,m3\n,,\n".encode()
    p = preview_file(data, "inventory.CSV")  # 扩展名大小写都行
    assert p.file_type == "csv" and p.sheets == ["csv"]
    assert p.rows[0].cells == ["Activity", "Amount", "Unit"]  # BOM 已去掉
    assert p.rows[1].cells == ["Water", "3", "m3"]  # CSV 里一切都是文字
    assert p.rows[2].cells == [None, None, None]


def test_csv_in_windows_encoding():
    data = "Activity,Unit\nCaf\xe9,kg\n".encode("cp1252")
    p = preview_file(data, "old.csv")
    assert p.rows[1].cells == ["Caf\xe9", "kg"]


@pytest.mark.parametrize(
    ("data", "name", "sheet", "code"),
    [
        (b"hello", "notes.txt", None, "unsupported_file_type"),
        (b"not really excel", "broken.xlsx", None, "unreadable_file"),
        (make_xlsx({"S": [["a"]]}), "ok.xlsx", "Missing", "sheet_not_found"),
        (b"a,b\n", "ok.csv", "Sheet2", "sheet_not_found"),
    ],
    ids=["txt-file", "broken-xlsx", "missing-sheet", "csv-has-one-sheet"],
)
def test_errors_have_a_code_and_a_message(data, name, sheet, code):
    with pytest.raises(FilePreviewError) as err:
        preview_file(data, name, sheet=sheet)
    assert err.value.code == code
    assert err.value.message  # 有给用户看的说明
