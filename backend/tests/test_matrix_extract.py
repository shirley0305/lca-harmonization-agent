"""测试 Matrix 抽取（#7）：用现场生成的小 Matrix（照专家 ISO 表的结构，数字是虚构的）。"""

import io

import pytest
from openpyxl import Workbook

from app.matrix_extract import MatrixExtractError, extract_matrix

STAGES = ["Pre-engagement", "Operations", "Demobilisation"]


def matrix_rows(extra_rows=()):
    """一个 3 阶段的小 ISO 表：表头在第 2 行，Conversion 之后是 I/O 过程列。"""
    #        A                        B        C               D     E     F(阶段1) G(阶段2) H(阶段3) I(Conversion) J(I/O)
    return [
        [
            None,
            None,
            None,
            None,
            None,
            "Primary Processes",
            None,
            None,
            None,
            "I/O Processes",
        ],
        [
            "Matrix A",
            "Unit",
            "Input/Output/Intermediate",
            "FU",
            None,
            *STAGES,
            "Conversion",
            "Laptop",
        ],
        ["Service (awarded)", "unit", "intermediate", 0, None, 1, -1, 0, 0, 0],
        ["Service (operated)", "unit", "intermediate", 0, None, 0, 1, -1, 0, 0],
        ["Service (done)", "unit", "intermediate", 0, None, 0, 0, 1, -1, 0],
        [
            "Service in m2*man-day",
            "m2*man-day",
            "intermediate",
            1,
            None,
            0,
            0,
            0,
            500,
            0,
        ],
        ["Laptop", "unit", "input", 0, None, -0.5, -0.5, 0, 0, 1],
        ["Electricity (laptop)", "kWh", "Input", 0, None, -2, 0, 0, 0, 0],
        ["Waste (laptop)", "kg", "output", 0, None, 0, 0, 1.2, 0, 0],
        ["Unused item", "unit", "input", 0, None, 0, 0, 0, 0, 0],
        *extra_rows,
        ["Spare 13", None, None, None, None, None, None, None, None, None],
        [],
        ["Scaling Factor", None, None, None, None, 1, 1, 1, 1, None],
        [
            "Matrix B (Emission Factor)",
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
        ],
        [
            "Fossil emissions",
            0,
            "input",
            0,
            None,
            -9,
            0,
            0,
            0,
            0,
        ],  # 不是清单，不能读进来
    ]


def make_xlsx(sheets: dict[str, list[list]]) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def extract(rows=None, **kwargs):
    data = make_xlsx({"Cover": [["notes"]], "Matrix (T1) ISO": rows or matrix_rows()})
    return extract_matrix(data, **kwargs)


def test_finds_the_iso_sheet_header_and_stages():
    r = extract()
    assert r.sheet == "Matrix (T1) ISO"  # 自动找到名字以 ISO 结尾的表
    assert r.header_row == 2
    assert r.stages == STAGES  # Conversion 不算阶段


def test_one_activity_per_flow_and_stage_with_positive_quantity():
    r = extract()
    got = [(f.name, f.stage, f.flow_type, f.quantity, f.source_row) for f in r.flows]
    assert got == [
        ("Laptop", "Pre-engagement", "input", 0.5, 7),
        ("Laptop", "Operations", "input", 0.5, 7),
        ("Electricity (laptop)", "Pre-engagement", "input", 2.0, 8),  # “Input” 大写也认
        ("Waste (laptop)", "Demobilisation", "output", 1.2, 9),
    ]
    assert r.flows[0].raw_value == -0.5  # 原始值保留


def test_intermediate_flows_link_the_stages_in_order():
    r = extract()
    assert [(link.from_stage, link.to_stage) for link in r.links] == [
        ("Pre-engagement", "Operations"),
        ("Operations", "Demobilisation"),
    ]  # 最后一个阶段的产出进 Conversion，不是阶段之间的链


def test_reference_flow_and_conversion_factor():
    ref = extract().reference_flow
    assert ref.name == "Service in m2*man-day"
    assert ref.unit == "m2*man-day"
    assert ref.conversion_factor == 500


def test_empty_spare_and_non_inventory_rows_are_skipped():
    r = extract()
    assert r.empty_rows == [10]  # “Unused item” 全是 0
    names = {f.name for f in r.flows}
    assert "Spare 13" not in names
    assert "Fossil emissions" not in names  # Scaling Factor 以下不是清单
    assert r.warnings == []


def test_wrong_sign_is_reported_not_hidden():
    bad = ["Electric scooter", "kWh", "input", 0, None, 0, 7, 0, 0, 0]  # 输入应为负数
    r = extract(matrix_rows(extra_rows=[bad]))
    assert any("Electric scooter" in w and "unexpected sign" in w for w in r.warnings)
    scooter = next(f for f in r.flows if f.name == "Electric scooter")
    assert scooter.quantity == 7  # 仍然读出来，交给研究员判断


def test_sheet_can_be_chosen():
    r = extract(sheet="Matrix (T1) ISO")
    assert r.stages == STAGES


@pytest.mark.parametrize(
    ("data", "sheet", "code"),
    [
        (b"not excel", None, "unreadable_file"),
        (make_xlsx({"Inventory": [["a", "b"]]}), None, "not_a_matrix"),
        (make_xlsx({"X ISO": [["Activity", "Amount"]]}), None, "no_header"),
        (make_xlsx({"X ISO": [["a"]]}), "Missing", "sheet_not_found"),
    ],
    ids=["not-excel", "no-iso-sheet", "no-header", "missing-sheet"],
)
def test_files_that_are_not_a_matrix_give_a_clear_error(data, sheet, code):
    with pytest.raises(MatrixExtractError) as err:
        extract_matrix(data, sheet=sheet)
    assert err.value.code == code


# ---------- 第二种版式：活动清单（专业服务的 Matrix），数字是虚构的 ----------


def list_rows():
    """照专业服务 Matrix 的结构：表头在第 3 行，阶段 / 过程只写在每组第一行。"""
    return [
        [],
        [None, None, None, None, None, None, None, "Total emissions"],
        [
            None,
            "Life Cycle Stage",
            None,
            "Process",
            "Activity Data",
            "Activity Data Amount",
            "Unit",
            "Emission Factor Name",
            "Result",
            "Unit",
        ],
        [
            None,
            1,
            "Organization Level (Overhead)",
            "Company inputs",
            "Fuel",
            0,
            "#REF!",
            "Diesel",
            0,
            "kg",
        ],
        [None, None, None, None, "Electricity", 1200, "kWh", "Grid", 600, "kg"],
        [None, None, None, None, "Water", 30.5, "m3", "Water EF", 12, "kg"],
        [
            None,
            2,
            "Contract Level",
            "Contract specific",
            "Laptop",
            0.1,
            "unit",
            "Laptop EF",
            20,
            "kg",
        ],
        [
            None,
            None,
            None,
            None,
            "Waste (Laptop)",
            0.2,
            "kg",
            "Incineration",
            0.1,
            "kg",
        ],
        [],
        [None, None, None, None, None, None, "Further Analysis", "Item"],
        [
            None,
            None,
            None,
            None,
            None,
            1,
            "Organization Level (Overhead)",
            "Total emissions/year",
        ],
    ]


def test_activity_list_layout_is_read_row_by_row():
    data = make_xlsx({"Demo C1 (ISO)": list_rows(), "Demo C1 (PACT)": [["other"]]})
    r = extract_matrix(data)
    assert r.sheet == "Demo C1 (ISO)"  # “(ISO)” 结尾也认，(PACT) 不读
    assert r.layout == "activity_list"
    assert r.header_row == 3
    assert r.stages == ["Organization Level (Overhead)", "Contract Level"]
    got = [
        (f.source_row, f.name, f.quantity, f.unit, f.stage, f.process) for f in r.flows
    ]
    assert got == [
        (
            5,
            "Electricity",
            1200,
            "kWh",
            "Organization Level (Overhead)",
            "Company inputs",
        ),
        (6, "Water", 30.5, "m3", "Organization Level (Overhead)", "Company inputs"),
        (7, "Laptop", 0.1, "unit", "Contract Level", "Contract specific"),
        (8, "Waste (Laptop)", 0.2, "kg", "Contract Level", "Contract specific"),
    ]  # 阶段 / 过程往下沿用；“Further Analysis” 以下不读
    assert all(f.flow_type is None for f in r.flows)  # 这种版式没有输入 / 输出列
    assert r.empty_rows == [4]  # 数量为 0（单位是 #REF! 也不报警告）
    assert r.links == [] and r.reference_flow is None
    assert r.warnings == []


def test_activity_list_reports_a_broken_unit_on_a_used_row():
    rows = list_rows()
    rows[4] = [None, None, None, None, "Electricity", 1200, "#REF!", "Grid", 600, "kg"]
    r = extract_matrix(make_xlsx({"Demo C1 (ISO)": rows}))
    electricity = next(f for f in r.flows if f.name == "Electricity")
    assert electricity.unit == ""
    assert any("Electricity" in w and "#REF!" in w for w in r.warnings)
