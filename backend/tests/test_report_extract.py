"""LCA 报告（.docx）清单表抽取的测试（S3，app/report_extract.py）+ 预览和导入接口。

真实报告不进仓库：这里现场生成一份虚构的小 Word 报告，照真实报告的结构做——
大标题分两段工艺、每个过程一张清单表、方向写在合并单元格里、数量有范围 / 带说明 / N/A / 约等于 0、
最后一张汇总表（Overall），以及一张不是清单的结果表。数字全是虚构的。
"""

# ruff: noqa: F811
# ↑ 测试环境 client 写在 test_api_mappings.py，导入后 pytest 按参数名交给下面的测试

import io
import json
import zipfile
from xml.sax.saxutils import escape

import pytest
from test_api_inventory import new_datapoint
from test_api_mappings import client  # noqa: F401

from app.matrix_extract import MatrixExtractError
from app.report_extract import (
    REPORT_TABLES,
    _describe,
    extract_report,
    flow_key,
    parse_quantity,
    stage_name,
)

NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def heading(text: str, level: int = 1) -> str:
    return (
        f'<w:p><w:pPr><w:pStyle w:val="Heading{level}"/></w:pPr>'
        f"<w:r><w:t>{escape(text)}</w:t></w:r></w:p>"
    )


def para(text: str) -> str:
    return f"<w:p><w:r><w:t>{escape(text)}</w:t></w:r></w:p>"


def table(rows: list[list]) -> str:
    """单元格：文字，或 (文字, "span2") 横向合并两列，或 (文字, "vmerge") 纵向合并的后续格。"""
    out = []
    for row in rows:
        cells = []
        for c in row:
            pr = ""
            if isinstance(c, tuple):
                c, kind = c
                pr = (
                    '<w:tcPr><w:gridSpan w:val="2"/></w:tcPr>'
                    if kind == "span2"
                    else "<w:tcPr><w:vMerge/></w:tcPr>"
                )
            cells.append(f"<w:tc>{pr}{para(c)}</w:tc>")
        out.append(f"<w:tr>{''.join(cells)}</w:tr>")
    return f"<w:tbl>{''.join(out)}</w:tbl>"


def docx(*parts: str) -> bytes:
    body = "".join(parts)
    xml = f'<?xml version="1.0" encoding="UTF-8"?><w:document {NS}><w:body>{body}</w:body></w:document>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


HEAD = ["Process", None, "Quantity", "Unit (per day)"]


def inv(process: str, rows: list[list]) -> str:
    return table([[h if h else process for h in HEAD], *rows])


REPORT = docx(
    heading("Introduction"),
    para("Some text."),
    heading("LCA of Plant X – Mechanical Process"),
    heading("Life Cycle Inventory", 2),
    para("Table 1 Crushing"),
    inv(
        "Crushing",
        [
            ["Inputs", "Scrap", "1,000", "kg"],
            [("", "vmerge"), "Electricity", "N/A", "kWh"],
            ["", "", "", ""],
            ["Outputs", "Prepared scrap", "1,000", "kg"],
            ["", "Dust", "~0", "kg"],
        ],
    ),
    inv(
        "Milling",
        [
            ["Inputs", "Scrap (prepared)", "1000", "kg"],  # 名字不同，靠数量和单位连
            ["", "Electricity", "50-70", "kWh"],
            ["Outputs", "Powder", "900", "kg"],
            ["", "Fines", ("(considered as powder)", "span2")],
        ],
    ),
    inv(
        "Overall",
        [["Inputs", "Scrap", "1000", "kg"], ["Outputs", "Powder", "900", "kg"]],
    ),
    table([["Impact category", "Total", "Unit"], ["GHG", "0.2", "kg CO2 eq"]]),
    heading("LCA of Plant X – Chemical Process"),
    inv(
        "Leaching",
        [
            ["Inputs", "Powder", "500", "kg"],
            ["", "Water", "300 (recycled water)", "Litre"],
            ["", "Acid", "100", "kg"],
            ["Outputs or intermediate", "Leachate", "<800", "Litre"],
        ],
    ),
    inv(
        "Filtration",
        [
            ["Inputs", "Leachate (filtered)", "800", "Litre"],  # 同名（去掉括号）
            ["", "Electricity", "10", "kwh"],
            ["Outputs", "Product", "40", "kg"],
            ["", "Water", "0", ""],
        ],
    ),
)


# ---------- 小函数 ----------


@pytest.mark.parametrize(
    ("text", "value", "note", "warns"),
    [
        ("3150", 3150, "", False),
        ("15,560", 15560, "", False),
        ("1294-1400", 1347, "", True),
        ("6000 (recycled water)", 6000, "recycled water", False),
        ("<3000", 3000, "", True),
        ("N/A", None, "", True),
        ("~0", None, "", True),
        ("close to 0", None, "", True),
        ("0", None, "", True),
        ("(considered as BM)", None, "", True),
        ("", None, "", True),
    ],
)
def test_quantities_written_for_people_are_read_or_skipped_with_a_reason(
    text, value, note, warns
):
    q = parse_quantity(text)
    assert (q.value, q.note, bool(q.warning)) == (value, note, warns)


def test_stage_names_and_flow_keys():
    assert (
        stage_name("LCA of TES-B LCO LIB Facility – Chemical Process")
        == "Chemical Process"
    )
    assert stage_name("") == "Process"
    assert (
        flow_key("Delaminated material (still includes plastics)")
        == "delaminated material"
    )
    assert _describe([2, 3, 4, 17, 18]) == "Tables 2–4, 17–18"
    assert _describe([5]) == "Table 5"


# ---------- 整份报告 ----------


def test_inventory_tables_become_flows_stages_and_links():
    r = extract_report(REPORT)
    assert r.layout == REPORT_TABLES
    assert r.stages == ["Mechanical Process", "Chemical Process"]
    assert r.sheet == "Tables 1–2, 5–6"  # 汇总表（3）和结果表（4）不读

    flows = {(f.process, f.name): f for f in r.flows}
    assert set(flows) == {
        ("Crushing", "Scrap"),
        ("Milling", "Electricity"),
        ("Milling", "Powder"),
        ("Leaching", "Powder"),  # 跨阶段同名不连：化学工艺的投入
        ("Leaching", "Water (recycled water)"),  # 括号说明并进名字
        ("Leaching", "Acid"),
        ("Filtration", "Electricity"),
        ("Filtration", "Product"),
    }
    electricity = flows[("Milling", "Electricity")]
    assert (electricity.quantity, electricity.unit, electricity.flow_type) == (
        60,
        "kWh",
        "input",
    )
    assert electricity.stage == "Mechanical Process" and electricity.source_row == 3
    assert flows[("Filtration", "Product")].flow_type == "output"  # 方向往下沿用

    links = {
        (link.from_process, link.to_process, link.flow_name, link.amount)
        for link in r.links
    }
    assert links == {
        ("Crushing", "Milling", "Prepared scrap", 1000),  # 数量和单位相同
        ("Leaching", "Filtration", "Leachate", 800),  # 同名
    }

    text = "\n".join(r.warnings)
    assert "Table 3 ('Overall') looks like a summary" in text
    assert "Table 1 row 3 ('Electricity'): no quantity given, skipped." in text
    assert "about zero" in text and "is not a quantity" in text
    assert "midpoint 60 is used" in text and "upper bound 800 is used" in text
    assert "because the quantity and unit are the same" in text


def test_a_document_without_inventory_tables_is_refused():
    with pytest.raises(MatrixExtractError) as e:
        extract_report(docx(table([["Impact category", "Total"], ["GHG", "1"]])))
    assert e.value.code == "no_inventory_tables"
    with pytest.raises(MatrixExtractError) as e:
        extract_report(b"not a zip")
    assert e.value.code == "unreadable_file"


def test_a_document_with_an_xml_bomb_is_refused_not_expanded():
    """上传的文件不可信：带实体展开的 XML（“XML 炸弹”）直接拒绝（defusedxml）。"""
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w") as z:
        z.writestr(
            "word/document.xml",
            '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaaaaaaaa">'
            '<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>'
            f"<w:document {NS}><w:body>&b;</w:body></w:document>",
        )
    with pytest.raises(MatrixExtractError) as e:
        extract_report(bomb.getvalue())
    assert e.value.code == "unreadable_file"


# ---------- 接口 ----------

DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def send(content: bytes, name: str = "report.docx"):
    return {"file": (name, content, DOCX_TYPE)}


def test_preview_shows_each_table_as_a_sheet_starting_with_an_inventory_table(client):
    r = client.post("/api/v1/files/preview", files=send(REPORT))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["file_type"] == "docx"
    assert body["sheets"] == [f"Table {n}" for n in range(1, 7)]
    assert body["sheet"] == "Table 1"
    assert body["rows"][0]["cells"] == [
        "Process",
        "Crushing",
        "Quantity",
        "Unit (per day)",
    ]
    other = client.post(
        "/api/v1/files/preview?sheet=Table 4", files=send(REPORT)
    ).json()
    assert other["rows"][0]["cells"] == ["Impact category", "Total", "Unit"]
    empty = client.post("/api/v1/files/preview", files=send(docx(para("No tables"))))
    assert empty.status_code == 422 and empty.json()["code"] == "no_tables"


def test_a_report_is_recognised_and_imported_with_its_process_links(client):
    guess = client.post("/api/v1/files/columns", files=send(REPORT)).json()
    assert guess["layout"] == REPORT_TABLES and guess["sheet"] == "Tables 1–2, 5–6"

    dp = new_datapoint(client)
    r = client.post(f"/api/v1/datapoints/{dp}/files", files=send(REPORT))
    assert r.status_code == 201, r.text
    result = r.json()
    assert result["layout"] == REPORT_TABLES
    assert (result["activities"], result["links"]) == (8, 2)
    assert result["stages"] == ["Mechanical Process", "Chemical Process"]

    acts = client.get(f"/api/v1/datapoints/{dp}/activities").json()
    water = next(a for a in acts if a["name"].startswith("Water"))
    assert (water["unit"], water["std_unit"]) == (
        "Litre",
        "l",
    )  # 原样保留 + 按单位表标准化
    files = client.get(f"/api/v1/datapoints/{dp}/files").json()
    assert (
        files[0]["layout"] == REPORT_TABLES and files[0]["sheet"] == "Tables 1–2, 5–6"
    )

    process_map = client.get(f"/api/v1/datapoints/{dp}/process-map").json()
    assert len(process_map["links"]) == 2


def test_other_word_tables_can_be_imported_with_a_column_mapping(client):
    plain = docx(
        table(
            [["Item", "Amount", "Unit"], ["Diesel", "120", "L"], ["Paper", "5", "kg"]]
        )
    )
    guess = client.post("/api/v1/files/columns", files=send(plain)).json()
    assert guess["layout"] is None and guess["header_row"] == 1

    dp = new_datapoint(client)
    mapping = {"header_row": 1, "columns": {"0": "name", "1": "quantity", "2": "unit"}}
    r = client.post(
        f"/api/v1/datapoints/{dp}/files?sheet=Table 1",
        files=send(plain),
        data={"mapping": json.dumps(mapping)},
    )
    assert r.status_code == 201, r.text
    names = [
        a["name"] for a in client.get(f"/api/v1/datapoints/{dp}/activities").json()
    ]
    assert names == ["Diesel", "Paper"]
