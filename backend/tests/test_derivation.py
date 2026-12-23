"""第 6 项：从问卷原始答案推算数量——公式计算器、读推算过程、看 / 改参数的接口。

计算表是现场生成的（结构照专家的 “Cleaning - Calculation.xlsx”，数字虚构）。openpyxl 写的公式格没有
Excel 存下的结果，导入（读 Excel 存的值）会读到空的 → with_saved_values 把结果写进文件，和 Excel 存的一样。
"""

# ruff: noqa: F811
# ↑ 测试环境 client 写在 test_api_mappings.py，导入后 pytest 按参数名交给下面的测试

import io
import re
import zipfile
from types import SimpleNamespace

import openpyxl
import pytest
from conftest import TEST_USER
from test_api_inventory import new_datapoint
from test_api_mappings import client  # noqa: F401
from test_calculation_sheet import HEADER

from app.api.runs import get_session_factory
from app.auth import current_user
from app.derivation import classify, describe, evaluate, read_derivation
from app.excel_formula import Formula, FormulaError
from app.main import app
from app.matrix_extract import extract_matrix
from app.models import UserRole

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# ---------- 公式计算器 ----------


def calc(text, cells=None):
    cells = cells or {}

    def lookup(sheet, col, row, blank=0.0):
        v = cells.get((sheet, col, row))
        if isinstance(v, str):
            raise FormulaError("text")
        return blank if v is None else v

    return Formula.parse(text).evaluate(lookup)


def test_arithmetic_follows_excel():
    assert calc("=1+2*3") == 7
    assert calc("=(1+2)*3") == 9
    assert calc("=2^3*2") == 16
    assert calc("=-2+5") == 3
    assert calc("=50%*4") == 2
    assert calc("=H1*30%", {(None, 8, 1): 10}) == pytest.approx(3)
    assert calc("=$H$1/H2", {(None, 8, 1): 1, (None, 8, 2): 4}) == 0.25
    assert calc("=H9", {}) == 0  # 空格在算术里当 0（和 Excel 一样）


def test_functions_round_like_excel():
    assert calc("=ROUND(2.5,0)") == 3 and calc("=ROUND(-2.5,0)") == -3  # .5 远离 0
    assert calc("=ROUND(2.345,2)") == 2.35
    assert calc("=ROUNDUP(0.6*32*1.3,0)") == 25
    assert calc("=ROUNDDOWN(1.99,0)") == 1
    cells = {(None, 8, 1): 1, (None, 8, 2): "Daily", (None, 8, 3): 5}
    assert calc("=SUM(H1:H4)", cells) == 6  # 跳过文字和空格
    assert calc("=AVERAGE(H1:H4)", cells) == 3
    assert calc("=MAX(H1,H3,2)", cells) == 5


def test_unknown_or_unsafe_formulas_are_refused():
    for bad in [
        "=VLOOKUP(H1,A1:B2,2)",
        "=__import__('os')",
        "=#REF!*2",
        "=H1*",
        "=1+(2",
    ]:
        with pytest.raises(FormulaError):
            calc(bad)
    with pytest.raises(FormulaError):
        calc("=1/0")
    with pytest.raises(FormulaError):
        calc("=H2*2", {(None, 8, 2): "Daily"})


def test_references_and_other_sheets():
    f = Formula.parse("='Overall Calculation'!E16*H5+SUM(L1:L2)")
    assert [r.address for r in f.refs] == ["'Overall Calculation'!E16", "H5", "L1:L2"]


# ---------- 一张带公式的计算表 ----------


def row(name=None, io=None, label=None, source=None, given=None, unit=None, note=None, qty=None, qunit=None, stage=(None, None, None)):  # fmt: skip
    #       A, B, C (阶段编号、阶段、过程)  D     E   F      G       H      I     J     K     L    M
    return [*stage, name, io, label, source, given, unit, note, None, qty, qunit]


ROWS = [
    ["Name of Company:", None, "Demo Cleaning Co"],  # 第 1 行
    ["Duration of full contract in days*", None, 300],  # 第 2 行：C2
    HEADER[:13],  # 第 3 行
    row("Laptop", "Input", None, "Provided by company", 2, "unit", stage=(1, "Pre-engagement", "Bidding")),  # 4
    row(label="Lifespan of the equipment", source="Manufacturer PCF", given=5, unit="years"),  # 5
    row(given="=H5*(8*5*52)", unit="hours"),  # 6：接着上一行换算，没有名字
    row(label="Operating hours for this stage", source="A*STAR assumption", given=40, unit="hours"),  # 7
    row(label="Lifespan factor", source="Calculated", given="=H7/H6", unit="%", qty="=H4*H8", qunit="unit"),  # 8
    row("Electricity (Laptop)", "Input", "Power rating", "Provided by company", 65, "W"),  # 9
    row(given="=H9*0.001", unit="kW"),  # 10
    row(label="Load factor", given=0.6, unit="%", note="Assumed"),  # 11
    row(label="Operating hours for this stage", given="=H7", unit="hours", qty="=H4*H10*H11*H12", qunit="kWh"),  # 12
    row("Scrubber", "Input", "Duration of contract", "Provided", "=C2", "days", qty="=ROUNDUP(H13/365,0)", qunit="unit"),  # 13
    row("Printer", "Input", "Pages", None, "=#REF!*2", qty="=H14", qunit="unit"),  # 14：专家文件里坏掉的公式
]  # fmt: skip
# Excel 存下的结果（with_saved_values 写进文件）
SAVED = {"H6": 10400, "H8": 40 / 10400, "L8": 2 * 40 / 10400, "H10": 0.065, "H12": 40,
         "L12": 2 * 0.065 * 0.6 * 40, "H13": 300, "L13": 1, "H14": 5, "L14": 5}  # fmt: skip
SHEET = "Demo (C1)"


def with_saved_values(data: bytes, values: dict[str, float]) -> bytes:
    """把公式的结果写进 xlsx（openpyxl 只写公式、不写结果；Excel 两个都存）。"""
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            content = src.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                text = content.decode()
                for addr, v in values.items():
                    text = re.sub(
                        # 装了 lxml（python-docx 带来的）时 openpyxl 写 <v></v>，否则写 <v/>
                        rf'(<c r="{addr}"[^>]*><f>[^<]*</f>)(?:<v ?/>|<v></v>)',
                        rf"\g<1><v>{v!r}</v>",
                        text,
                    )
                content = text.encode()
            dst.writestr(item, content)
    return out.getvalue()


def calc_file() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = SHEET
    for r in ROWS:
        ws.append(r)
    b = io.BytesIO()
    wb.save(b)
    return with_saved_values(b.getvalue(), SAVED)


def derivation():
    data = calc_file()
    ex = extract_matrix(data, sheet=SHEET)
    return ex, read_derivation(
        data, SHEET, ex.header_row, [f.source_row for f in ex.flows]
    )


def test_the_file_reads_like_an_expert_calculation_sheet():
    ex, _ = derivation()
    assert [(f.name, f.source_row, round(f.quantity, 4)) for f in ex.flows] == [
        ("Laptop", 8, 0.0077),
        ("Electricity (Laptop)", 12, 3.12),
        ("Scrubber", 13, 1),
        ("Printer", 14, 5),
    ]


def test_each_quantity_is_traced_back_to_its_parameters():
    _, d = derivation()
    cells = d.cells
    assert describe(cells["L12"]["formula"], cells, SHEET) == (
        "Laptop × Power rating (kW) × Load factor × Operating hours for this stage"
    )
    assert evaluate(cells, "L12", SHEET) == pytest.approx(3.12)
    # 没有名字的换算行：用上面参数的名字 + 单位，来源也沿用
    assert cells["H6"]["label"] == "Lifespan of the equipment (hours)"
    assert (
        cells["H6"]["source"] == "Manufacturer PCF"
        and cells["H6"]["kind"] == "calculated"
    )
    # 表头上方的合同信息
    assert cells["C2"]["label"] == "Duration of full contract in days"
    kinds = {k: cells[k]["kind"] for k in ("H4", "H5", "H7", "H11", "C2")}
    assert kinds == {
        "H4": "company",
        "H5": "reference",
        "H7": "assumption",
        "H11": "assumption",  # 来源空着，备注写 Assumed
        "C2": "not_stated",
    }
    assert (
        cells["H13"]["value"] == 300 and cells["L13"]["value"] == 1
    )  # =ROUNDUP(300/365,0)
    assert d.broken == {14: "=H14"}  # 用到的 H14 是坏掉的 #REF!


def test_source_kinds():
    assert classify("Provided by company", "", False) == "company"
    assert classify("A*STAR assumptions and calculations", "", False) == "assumption"
    assert classify("PCR", "", False) == "reference"
    assert classify("", "see https://example.com", False) == "reference"
    assert classify("", "", True) == "calculated"
    assert classify("", "", False) == "not_stated"


# ---------- 接口 ----------


def import_calc(client):
    dp = new_datapoint(client)
    r = client.post(
        f"/api/v1/datapoints/{dp}/files?sheet=Demo%20(C1)",
        files={"file": ("calc.xlsx", calc_file(), XLSX)},
    )
    assert r.status_code == 201, r.text
    acts = {
        a["name"]: a for a in client.get(f"/api/v1/datapoints/{dp}/activities").json()
    }
    return dp, acts


def test_the_derivation_of_an_imported_activity(client):
    dp, acts = import_calc(client)
    r = client.get(
        f"/api/v1/activities/{acts['Electricity (Laptop)']['id']}/derivation"
    )
    body = r.json()
    assert body["available"] and body["cell"] == "L12"
    assert body["quantity"] == pytest.approx(3.12) and body["unit"] == "kWh"
    assert body["expression"].startswith("Laptop × Power rating (kW)")
    steps = {s["cell"]: s for s in body["steps"]}
    assert list(steps) == ["H4", "H7", "H9", "H10", "H11", "H12"]  # 按表里的行号
    assert steps["H11"]["kind"] == "assumption" and steps["H11"]["editable"]
    assert (
        not steps["H10"]["editable"]
        and steps["H10"]["expression"] == "Power rating × 0.001"
    )
    # 坏掉的公式：导入时记成数据问题（FR-16）
    checks = client.get(f"/api/v1/datapoints/{dp}/data-checks").json()["issues"]
    assert [
        (i["activity"], i["type"]) for i in checks if i["type"] == "broken_formula"
    ] == [("Printer", "broken_formula")]


def test_changing_an_assumption_recalculates_every_activity_that_uses_it(client):
    dp, acts = import_calc(client)
    laptop, power = acts["Laptop"]["id"], acts["Electricity (Laptop)"]["id"]
    url = f"/api/v1/activities/{power}/derivation"

    # 使用小时数 40 → 20：笔记本（寿命份额）和它的用电都减半
    r = client.put(f"{url}/H7", json={"value": 20, "note": "Bidding took 20 hours"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert sorted(c["name"] for c in body["changed"]) == [
        "Electricity (Laptop)",
        "Laptop",
    ]
    assert body["derivation"]["quantity"] == pytest.approx(1.56)
    h7 = next(s for s in body["derivation"]["steps"] if s["cell"] == "H7")
    assert h7["value"] == 20 and h7["original"] == 40 and h7["changed"]
    assert (
        h7["change_note"] == "Bidding took 20 hours"
        and h7["changed_by"]
        and h7["changed_at"]
    )
    now = {a["id"]: a for a in client.get(f"/api/v1/datapoints/{dp}/activities").json()}
    assert now[power]["quantity"] == pytest.approx(1.56)
    assert now[laptop]["quantity"] == pytest.approx(2 * 20 / 10400)
    log = client.get(f"/api/v1/datapoints/{dp}/audit-log").json()
    changes = [e for e in log if e["action"] == "change_parameter"]
    assert len(changes) == 2 and changes[0]["after"]["note"] == "Bidding took 20 hours"

    # 改回文件里的值
    r = client.put(f"{url}/H7", json={"value": None, "note": "Back to the file"})
    assert r.json()["derivation"]["quantity"] == pytest.approx(3.12)
    h7 = next(s for s in r.json()["derivation"]["steps"] if s["cell"] == "H7")
    assert not h7["changed"] and h7["change_note"] is None

    # 公式格、空的说明、算不出来（除以 0）都不改
    assert (
        client.put(f"{url}/H10", json={"value": 1, "note": "x"}).json()["code"]
        == "not_editable"
    )
    assert client.put(f"{url}/H7", json={"value": 1, "note": ""}).status_code == 422
    bad = client.put(
        f"/api/v1/activities/{laptop}/derivation/H5", json={"value": 0, "note": "x"}
    )
    assert bad.status_code == 422 and bad.json()["code"] == "cannot_recalculate"
    assert client.get(url).json()["quantity"] == pytest.approx(3.12)  # 没改


def test_reviewers_cannot_change_parameters(client):
    _, acts = import_calc(client)
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(
        id=None, name="rex", email="rex@example.com",
        role=UserRole.REVIEWER, must_change_password=False,
    )  # fmt: skip
    r = client.put(
        f"/api/v1/activities/{acts['Laptop']['id']}/derivation/H7",
        json={"value": 1, "note": "x"},
    )
    app.dependency_overrides[current_user] = lambda: TEST_USER
    assert r.status_code == 403


def test_activities_from_other_layouts_have_no_derivation(client):
    from test_data_checks import import_matrix

    dp = import_matrix(client)
    a = client.get(f"/api/v1/datapoints/{dp}/activities").json()[0]
    body = client.get(f"/api/v1/activities/{a['id']}/derivation").json()
    assert body["available"] is False and "calculation sheet" in body["reason"]
    r = client.put(
        f"/api/v1/activities/{a['id']}/derivation/H1", json={"value": 1, "note": "x"}
    )
    assert r.json()["code"] == "no_derivation"


def test_the_ask_agent_lists_the_assumptions_behind_quantities(client):
    """研究问答（C1）的 assumptions 工具：计算表里标为假设的参数，和所在活动。"""
    from app.agent.ask import TOOLS, Context
    from app.models import Datapoint

    dp, _ = import_calc(client)
    with app.dependency_overrides[get_session_factory]()() as session:
        ctx = Context(session, session.get(Datapoint, dp), None, "no results yet")
        out = TOOLS["assumptions"].run(ctx, {})
    names = {(r["activity"]["name"], r["parameter"]) for r in out["largest"]}
    assert (
        "Laptop",
        "Operating hours for this stage",
    ) in names  # H7：A*STAR assumption
    assert ("Electricity (Laptop)", "Load factor") in names  # H11：备注写 Assumed
    assert out["assumptions"] == len(out["largest"])
