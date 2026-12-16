"""演示数据集（data/demo/）要一直能被系统导入：抽取代码改了也不能把演示文件弄坏。

三个文件：ISO 技术矩阵（demo_security_services.xlsx）、脱敏的问卷式计算表（demo_calculation_sheet.xlsx，#10）
和带人日分摊的活动清单（demo_contract.xlsx，12/15）。
"""

from pathlib import Path

from openpyxl import load_workbook

from app.matrix_extract import extract_matrix

DEMO = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "demo"
    / "demo_security_services.xlsx"
)


def test_demo_dataset_is_a_matrix_the_system_reads_cleanly():
    m = extract_matrix(DEMO.read_bytes())
    assert m.sheet == "Matrix (Demo) ISO"
    assert len(m.stages) == 4 and len(m.links) == 3
    assert len(m.flows) == 73 and m.warnings == []
    assert m.reference_flow is not None


def test_demo_dataset_says_its_quantities_are_fictitious():
    wb = load_workbook(DEMO, read_only=True)
    try:
        text = " ".join(
            str(v)
            for row in wb["About this file"].iter_rows(values_only=True)
            for v in row
            if v
        )
    finally:
        wb.close()
    assert "FICTITIOUS" in text and "DEMO DATASET" in text


CALC_DEMO = DEMO.parent / "demo_calculation_sheet.xlsx"


def test_de_identified_calculation_sheet_is_read_as_the_third_layout():
    m = extract_matrix(CALC_DEMO.read_bytes())  # 只有一张计算表：不选也能找到
    assert (m.sheet, m.layout) == ("Calculation (Demo)", "calculation_sheet")
    assert len(m.stages) == 6 and len(m.links) == 4 and len(m.flows) == 173
    assert m.reference_flow is None
    names = {f.name for f in m.flows}
    # 几个数量没有合计 → 每个一条（通勤按出行方式）；有 Total 的块只算一条
    assert "Transportation (Employee Commute) - Public Bus Only" in names
    # 底稿本身的结构问题照样报出来（只出现一次的中间流）
    assert any("appears only once" in w for w in m.warnings)


def test_calculation_sheet_demo_has_no_sources_remarks_or_expert_factors():
    wb = load_workbook(CALC_DEMO, read_only=True)
    try:
        sheet = [list(r) for r in wb["Calculation (Demo)"].iter_rows(values_only=True)]
        about = " ".join(
            str(v)
            for r in wb["About this file"].iter_rows(values_only=True)
            for v in r
            if v
        )
    finally:
        wb.close()
    header = [str(v or "").strip().lower() for v in sheet[2]]
    dropped = [
        header.index(h)
        for h in (
            "source of conversion factor",
            "remarks/assumptions",
            "check",
            "ef selected",
        )
    ]
    assert all(len(r) <= c or r[c] is None for r in sheet[3:] for c in dropped)
    text = " ".join(str(v) for r in sheet for v in r if v is not None).lower()
    assert "http" not in text
    assert "FICTITIOUS" in about and "DEMO DATASET" in about


CONTRACT_DEMO = DEMO.parent / "demo_contract.xlsx"


def test_contract_demo_is_an_activity_list_with_an_allocation():
    # 12/15：第三个演示文件，演示“全公司的量按人日分摊”
    m = extract_matrix(CONTRACT_DEMO.read_bytes())
    assert (m.sheet, m.layout) == ("Contract demo ISO", "activity_list")
    assert len(m.stages) == 2 and len(m.flows) == 26 and m.warnings == []
    assert m.allocation is not None and m.allocation.basis == "man-days"
    assert m.allocation.stage == m.stages[0]
    assert 0 < m.allocation.amount < m.allocation.total


def test_contract_demo_says_it_is_fictitious_and_has_only_the_inventory():
    wb = load_workbook(CONTRACT_DEMO, read_only=True)
    try:
        note = " ".join(
            str(v)
            for r in wb["About this file"].iter_rows(values_only=True)
            for v in r
            if v
        )
        header = next(
            r for r in wb["Contract demo ISO"].iter_rows(values_only=True) if any(r)
        )
    finally:
        wb.close()
    assert "FICTITIOUS" in note and "DEMO DATASET" in note
    assert "Emission Factor Name" not in header  # 不带专家选的因子
