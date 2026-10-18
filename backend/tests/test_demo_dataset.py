"""演示数据集（data/demo/）要一直能被系统导入：抽取代码改了也不能把演示文件弄坏。"""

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
