"""测试第三种版式：问卷式计算表（#10）。表是现场生成的，照专家计算表的结构，公司名和数字都是虚构的。"""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_api_inventory import XLSX, client, engine, new_datapoint  # noqa: F401
from test_matrix_extract import make_xlsx

from app.matrix_extract import CALCULATION_SHEET, MatrixExtractError, extract_matrix
from app.models import Activity, Process, ProcessLink, SourceFile

HEADER = [
    "Life Cycle Stage",
    None,
    "Process",
    "Activity Data",
    "Input/Output/Intermediate",
    "Conversion factor",
    "Source of conversion factor",
    "Quantity (provided by company)",
    "Units/Ref Flow",
    "Remarks/Assumptions",
    "Check",
    "Quantity (for input into LCA Platform)",
    "Ref Unit to match EF",
    "EF selected",
]


def row(
    stage_no=None,
    stage=None,
    process=None,
    name=None,
    io=None,
    label=None,
    given=None,
    given_unit=None,
    qty=None,
    unit=None,
    ef=None,
):
    #        A         B      C        D     E   F      G     H      I           J     K     L    M     N
    return [
        stage_no,
        stage,
        process,
        name,
        io,
        label,
        None,
        given,
        given_unit,
        None,
        None,
        qty,
        unit,
        ef,
    ]


def calc_rows(extra=()):
    return [
        ["Name of Company:", None, "Demo Cleaning Co"],  # 表头上方的公司信息：不读
        ["Value of the contract/project in SGD$", None, 123456],
        HEADER,
        row(
            1,
            "Pre-engagement",
            "Bidding",
            "Laptop",
            "Input",
            given=1,
            given_unit="unit",
        ),
        row(
            label="Lifespan factor",
            given=0.004,
            given_unit="%",
            qty=0.004,
            unit="unit",
            ef="laptop EF",
        ),
        row(
            name="Paper",
            io="Input",
            given=2.5,
            given_unit="kg",
            qty=2.5,
            unit="kg",
            ef="paper EF",
        ),
        row(name="List of all equipment procured"),  # 说明行，没有算好的数量
        row(name="Service (awarded)", io="Intermediate", qty=1, unit="unit"),
        row(
            2,
            "Operations",
            "Cleaning",
            "Service (awarded)",
            "Intermediate",
            qty=1,
            unit="unit",
        ),
        row(name="Detergent", io="Input", label="Quantity", given=6, given_unit="drum"),
        row(label="Weight of detergent", given=1.5, given_unit="kg", qty=9, unit="kg"),
        row(
            io="Input",
            label="Weight of floor detergent",
            given=2,
            given_unit="kg",
            qty=4,
            unit="kg",
        ),
        row(
            label="Total weight of all detergent", qty=13, unit="kg", ef="detergent EF"
        ),
        row(name="Employee commute", io="Input", label="Number of employees", given=10),
        row(
            label="Public Bus Only", given=0.5, qty=1000, unit="person-km", ef="bus EF"
        ),
        row(label="Car Only", given=0.25, qty=500, unit="person-km", ef="car EF"),
        row(label="No Transport Required", given=0.25, qty=0, unit="person-km"),
        row(
            "xx", name="Waste (paper)", io="Output", qty=2.5, unit="kg"
        ),  # 编号列里误敲的文字
        *extra,
        row(
            process="Disposal",
            name="Service (cleaned)",
            io="Intermediate",
            qty=1,
            unit="unit",
        ),
        row(
            3, "End", "Debrief", "Service (cleaned)", "Intermediate", qty=1, unit="unit"
        ),
        row(
            name="Service (done)", io="Intermediate", qty=1, unit="unit"
        ),  # 最后阶段的产出
    ]


def extract(rows=None, sheet="Demo (C1)", **sheets):
    data = make_xlsx(
        {"Overview": [["notes"]], "Demo (C1)": rows or calc_rows(), **sheets}
    )
    return extract_matrix(data, sheet=sheet)


def test_reads_the_calculated_quantities_of_each_block():
    r = extract()
    assert r.layout == CALCULATION_SHEET
    assert r.header_row == 3
    assert r.stages == [
        "Pre-engagement",
        "Operations",
        "End",
    ]  # 编号列里的 “xx” 不是阶段
    got = [
        (f.name, f.stage, f.process, f.flow_type, f.quantity, f.unit, f.source_row)
        for f in r.flows
    ]
    assert got == [
        ("Laptop", "Pre-engagement", "Bidding", "input", 0.004, "unit", 5),
        ("Paper", "Pre-engagement", "Bidding", "input", 2.5, "kg", 6),
        (
            "Detergent",
            "Operations",
            "Cleaning",
            "input",
            13,
            "kg",
            13,
        ),  # Total 行，不是零件
        (
            "Employee commute - Public Bus Only",
            "Operations",
            "Cleaning",
            "input",
            1000,
            "person-km",
            15,
        ),
        (
            "Employee commute - Car Only",
            "Operations",
            "Cleaning",
            "input",
            500,
            "person-km",
            16,
        ),
        ("Waste (paper)", "Operations", "Cleaning", "output", 2.5, "kg", 18),
    ]
    assert r.empty_rows == [17]  # 数量为 0
    assert r.reference_flow is None  # 计算表没有参考流，研究员在 Goal & Scope 里填


def test_intermediate_flows_link_the_processes_they_sit_in():
    r = extract()
    assert [
        (x.from_stage, x.from_process, x.to_stage, x.to_process) for x in r.links
    ] == [
        ("Pre-engagement", "Bidding", "Operations", "Cleaning"),
        ("Operations", "Disposal", "End", "Debrief"),
    ]


def test_data_problems_become_warnings():
    r = extract(
        calc_rows(
            extra=[
                row(
                    name="(leave this here first) Electricity",
                    io="Input",
                    qty=50,
                    unit="kWh",
                ),
                row(name="Service (lonely)", io="Intermediate", qty=1, unit="unit"),
            ]
        )
    )
    text = " | ".join(r.warnings)
    assert "unexpected text 'xx' in the stage number column" in text
    assert "looks like a draft note" in text
    assert "Service (lonely)" in text and "appears only once" in text
    assert "Service (done)" not in text  # 最后阶段只出现一次是正常的


def test_the_expert_column_and_company_details_are_not_read():
    r = extract()
    values = {f.name for f in r.flows} | {str(f.quantity) for f in r.flows}
    assert not any("EF" in v or "Demo Cleaning" in v for v in values)


def test_sheet_choice_with_several_calculation_sheets():
    # 预览选着的计算表 → 读它
    assert extract(sheet="Demo (C2)", **{"Demo (C2)": calc_rows()}).sheet == "Demo (C2)"
    # 选着的不是活动表、又有好几张计算表 → 要研究员选一张
    with pytest.raises(MatrixExtractError) as e:
        extract(sheet="Overview", **{"Demo (C2)": calc_rows()})
    assert (
        e.value.code == "choose_sheet"
        and "'Overview' is not an activity sheet" in e.value.message
    )
    # 只有一张计算表：不选也能自动找到
    assert extract(sheet=None).sheet == "Demo (C1)"


def test_import_through_the_api_with_the_previewed_sheet(client, engine):  # noqa: F811
    dp = new_datapoint(client)
    data = make_xlsx(
        {"Overview": [["notes"]], "Demo (C1)": calc_rows(), "Demo (C2)": calc_rows()}
    )
    r = client.post(
        f"/api/v1/datapoints/{dp}/files?sheet=Demo%20(C2)",
        files={"file": ("calc.xlsx", data, XLSX)},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["layout"], body["sheet"], body["activities"], body["links"]) == (
        "calculation_sheet",
        "Demo (C2)",
        6,
        2,
    )
    assert body["stages_adopted"] and body["stages"] == [
        "Pre-engagement",
        "Operations",
        "End",
    ]
    with Session(engine) as s:
        assert s.scalars(select(SourceFile)).one().kind == "questionnaire"
        names = {p.id: p.name for p in s.scalars(select(Process))}
        assert sorted(names.values()) == ["Bidding", "Cleaning", "Debrief", "Disposal"]
        links = [
            (names[x.from_process_id], names[x.to_process_id])
            for x in s.scalars(select(ProcessLink))
        ]
        assert links == [("Bidding", "Cleaning"), ("Disposal", "Debrief")]
        assert len(s.scalars(select(Activity)).all()) == 6

    # 没选工作表、文件里又有两张计算表 → 422，提示先选一张
    r = client.post(
        f"/api/v1/datapoints/{dp}/files", files={"file": ("other.xlsx", data, XLSX)}
    )
    assert r.status_code == 422 and r.json()["code"] == "choose_sheet"


def test_the_preview_opens_on_the_first_calculation_sheet():
    """11/2：多合同的计算表文件打开先显示第一张计算表，不是说明页 Overview（以前要自己换表）。"""
    from app.file_preview import preview_file

    data = make_xlsx(
        {"Overview": [["notes"]], "Demo (C1)": calc_rows(), "Demo (C2)": calc_rows()}
    )
    assert preview_file(data, "calc.xlsx").sheet == "Demo (C1)"
    assert preview_file(data, "calc.xlsx", sheet="Overview").sheet == "Overview"
    # 不是专家版式的文件：还是第一张
    other = make_xlsx({"Notes": [["a"]], "Data": [["Activity", "Amount"]]})
    assert preview_file(other, "x.xlsx").sheet == "Notes"
