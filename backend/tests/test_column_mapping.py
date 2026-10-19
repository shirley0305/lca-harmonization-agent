# ruff: noqa: F811  — client / engine 是从 test_api_inventory 借来的 pytest fixture
"""测试表头识别 + 列映射（#7 ①，FR-03）。

FR-03 的验收：在评估文件上，每一列要么对应正确，要么标出来让研究员手动设定。
评估文件 = 把演示数据集（虚构数量）拍平成普通表，换几套表头说法、打乱列顺序、上面加标题行
（需求里的“打乱表头的测试变体”）。LLM 一律用假的，测试不联网。
"""

import csv
import io
import json
from pathlib import Path

import pytest
from test_api_inventory import XLSX, client, engine, new_datapoint  # noqa: F401
from test_matrix_extract import make_xlsx

from app.agent.llm import FakeLLM, LLMError
from app.api.runs import get_llm_factory
from app.column_mapping import IGNORE, detect_header, extract_mapped, guess_columns
from app.main import app
from app.matrix_extract import MatrixExtractError, extract_matrix
from app.models import SourceFile

DEMO = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "demo"
    / "demo_security_services.xlsx"
)

# 几套表头说法（真实世界里常见的写法）；值 = 这一列应有的含义
VARIANTS = [
    {
        "Activity": "name",
        "Quantity": "quantity",
        "Unit": "unit",
        "Stage": "stage",
        "Process": "process",
        "Input/Output": "flow_type",
    },
    {
        "Item description": "name",
        "Qty": "quantity",
        "UoM": "unit",
        "Phase": "stage",
        "Step": "process",
        "Direction": "flow_type",
        "Remarks": IGNORE,
    },
    {
        "Flow name": "name",
        "Amount": "quantity",
        "Units": "unit",
        "Life cycle stage": "stage",
        "Source": IGNORE,
    },
    {
        "Material": "name",
        "Consumption": "quantity",
        "Unit of measure": "unit",
        "LCA stage": "stage",
        "Flow type": "flow_type",
    },
    # 认不出的说法：要么猜对，要么标出来（不允许不声不响地猜错）
    {
        "Thing": "name",
        "How much": "quantity",
        "Measure": "unit",
        "Part of job": "stage",
    },
]


def demo_rows():
    m = extract_matrix(DEMO.read_bytes())
    return [
        {
            "name": f.name,
            "quantity": f.quantity,
            "unit": f.unit,
            "stage": f.stage,
            "process": f.process,
            "flow_type": f.flow_type,
            IGNORE: "see note",
        }
        for f in m.flows
    ]


def variant_table(headers: dict[str, str], shuffle: int = 0) -> list[list]:
    """标题行 + 空行 + 表头 + 数据；列顺序按 shuffle 旋转。"""
    labels = list(headers)
    labels = labels[shuffle:] + labels[:shuffle]
    rows = [["Activity data for contract X (demo)"], [], labels]
    for d in demo_rows():
        rows.append([d[headers[label]] for label in labels])
    return rows


@pytest.mark.parametrize("variant", range(len(VARIANTS)))
def test_columns_are_mapped_correctly_or_flagged_on_the_evaluation_variants(variant):
    headers = VARIANTS[variant]
    rows = variant_table(headers, shuffle=variant)
    guess = guess_columns(rows)  # 没有 LLM：只用规则和内容
    assert guess.header_row == 3  # 标题行、空行之后
    expected = {label: role for label, role in headers.items()}
    for c in guess.columns:
        assert c.role == expected[c.label] or c.needs_review, (c.label, c.role)


def test_known_header_words_are_mapped_without_review():
    guess = guess_columns(variant_table(VARIANTS[1], shuffle=3))
    roles = {c.label: (c.role, c.needs_review) for c in guess.columns}
    assert roles["Item description"] == ("name", False)
    assert roles["Qty"] == ("quantity", False)
    assert roles["UoM"] == ("unit", False)
    assert roles["Phase"] == ("stage", False)
    assert roles["Remarks"] == (IGNORE, False) or roles["Remarks"][1]


def test_unknown_titles_use_the_column_contents_and_are_flagged():
    rows = variant_table({"Thing": "name", "How much": "quantity", "Way": "flow_type"})
    roles = {c.label: c for c in guess_columns(rows).columns}
    assert roles["Way"].role == "flow_type"  # 全是 input / output
    assert roles["How much"].role == "quantity" and roles["How much"].needs_review
    assert roles["Thing"].needs_review


def test_header_row_detection_skips_titles():
    rows = [
        ["Company A - activity data"],
        ["Prepared 2025"],
        [],
        ["No.", "Activity", "Qty", "Unit"],
        [1, "Paper", 2, "kg"],
    ]
    assert detect_header(rows) == 3


def test_the_llm_sees_only_column_titles_and_bad_answers_are_dropped():
    rows = [
        ["Activity", "Thing A", "Thing B"],
        ["Paper", 2.5, "kg"],
        ["Water", 1, "m3"],
    ]

    def answer(system, user):
        return {
            "columns": [
                {"index": 1, "role": "quantity", "confidence": 0.9},
                {"index": 2, "role": "colour", "confidence": 0.99},
            ]
        }

    llm = FakeLLM(answer)
    guess = guess_columns(rows, llm=llm)
    by = {c.label: c for c in guess.columns}
    assert (by["Thing A"].role, by["Thing A"].source, by["Thing A"].needs_review) == (
        "quantity",
        "llm",
        False,
    )
    assert by["Thing B"].needs_review  # 不合法的回答不用
    ((_, user),) = llm.calls
    assert "Thing A" in user and "Paper" not in user and "2.5" not in user  # 只发列标题


def test_llm_failure_leaves_the_columns_to_the_researcher():
    class Broken:
        model = "x"

        def complete_json(self, system, user):
            raise LLMError("down")

    guess = guess_columns([["Activity", "Zzz"], ["Paper", 1]], llm=Broken())
    assert any("not available" in w for w in guess.warnings)
    assert next(c for c in guess.columns if c.label == "Zzz").needs_review


def test_two_columns_for_one_meaning_keep_the_surest():
    guess = guess_columns([["Quantity", "Qty (old)", "Activity"], [1, 2, "Paper"]])
    roles = [(c.label, c.role) for c in guess.columns if c.role == "quantity"]
    assert roles == [("Quantity", "quantity")]
    assert any("Several columns" in w for w in guess.warnings)


def test_extract_with_a_confirmed_mapping():
    rows = [
        ["Demo"],
        ["Phase", "Step", "Item", "Qty", "UoM", "Dir"],
        ["Build", "Order", "Paper", 2.5, "kg", "Input"],
        [
            None,
            None,
            "Laptop",
            "1,000",
            "unit",
            "input",
        ],  # 阶段、过程往下沿用；“1,000” 也认
        [None, "Use", "Electricity", -40, "kWh", None],
        [None, None, "Total", 999, None, None],  # 合计行跳过
        [None, None, "Spare", 0, "kg", None],  # 数量为 0
        ["Close", None, "Waste", 3, "kg", "Output"],
    ]
    m = extract_mapped(
        rows,
        2,
        {0: "stage", 1: "process", 2: "name", 3: "quantity", 4: "unit", 5: "flow_type"},
        "Sheet1",
    )
    got = [
        (f.name, f.stage, f.process, f.flow_type, f.quantity, f.unit) for f in m.flows
    ]
    assert got == [
        ("Paper", "Build", "Order", "input", 2.5, "kg"),
        ("Laptop", "Build", "Order", "input", 1000, "unit"),
        ("Electricity", "Build", "Use", None, 40, "kWh"),
        ("Waste", "Close", "Use", "output", 3, "kg"),
    ]
    assert m.stages == ["Build", "Close"] and m.empty_rows == [7]
    assert m.layout == "mapped_table" and m.columns["2"] == "name"
    assert any("negative" in w for w in m.warnings) and any(
        "totals" in w for w in m.warnings
    )


@pytest.mark.parametrize(
    ("mapping", "code"),
    [
        ({0: "name"}, "mapping_incomplete"),
        ({0: "name", 1: "quantity", 2: "quantity"}, "bad_mapping"),
        ({0: "name", 1: "colour"}, "bad_mapping"),
    ],
)
def test_bad_mappings_are_refused(mapping, code):
    with pytest.raises(MatrixExtractError) as e:
        extract_mapped([["a", "b", "c"], ["x", 1, 2]], 1, mapping, "S")
    assert e.value.code == code


# ---------- 接口 ----------


@pytest.fixture
def no_llm():
    def factory():
        raise LLMError("not configured")

    app.dependency_overrides[get_llm_factory] = lambda: factory
    yield
    app.dependency_overrides.pop(get_llm_factory, None)


def as_csv(rows) -> bytes:
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return buf.getvalue().encode()


def test_columns_endpoint_recognises_expert_layouts(client, no_llm):
    r = client.post(
        "/api/v1/files/columns", files={"file": ("demo.xlsx", DEMO.read_bytes(), XLSX)}
    )
    assert r.status_code == 200
    assert r.json()["layout"] == "iso_matrix" and r.json()["columns"] == []


def test_csv_is_guessed_then_imported_with_the_confirmed_mapping(
    client, engine, no_llm
):
    data = as_csv(variant_table(VARIANTS[1]))
    r = client.post(
        "/api/v1/files/columns", files={"file": ("acts.csv", data, "text/csv")}
    )
    body = r.json()
    assert (body["layout"], body["sheet"], body["header_row"]) == (None, "csv", 3)
    assert any("AI suggestions are off" in w for w in body["warnings"])
    mapping = {str(c["index"]): c["role"] for c in body["columns"]}

    dp = new_datapoint(client)
    r = client.post(
        f"/api/v1/datapoints/{dp}/files",
        files={"file": ("acts.csv", data, "text/csv")},
        data={"mapping": json.dumps({"header_row": 3, "columns": mapping})},
    )
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["layout"] == "mapped_table" and s["activities"] == len(demo_rows())
    assert s["stages_adopted"]
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    with Session(engine) as session:
        profile = session.scalars(select(SourceFile)).one().profile
        assert profile["columns"] == mapping_without_ignore(mapping)


def mapping_without_ignore(mapping):
    return {
        k: v
        for k, v in sorted(mapping.items(), key=lambda kv: int(kv[0]))
        if v != IGNORE
    }


def test_a_changed_header_row_is_used(client, no_llm):
    data = as_csv([["x", "y"], ["Activity", "Qty"], ["Paper", 1]])
    r = client.post(
        "/api/v1/files/columns?header_row=2",
        files={"file": ("a.csv", data, "text/csv")},
    )
    assert r.json()["header_row"] == 2
    assert {c["label"]: c["role"] for c in r.json()["columns"]} == {
        "Activity": "name",
        "Qty": "quantity",
    }


def test_bad_mapping_json_is_a_clear_error(client, no_llm):
    dp = new_datapoint(client)
    r = client.post(
        f"/api/v1/datapoints/{dp}/files",
        files={"file": ("a.csv", b"Activity,Qty\nPaper,1\n", "text/csv")},
        data={"mapping": "not json"},
    )
    assert r.status_code == 422 and r.json()["code"] == "bad_mapping"


def test_an_xlsx_that_is_no_known_layout_gets_a_guess(client, no_llm):
    data = make_xlsx({"Inventory": variant_table(VARIANTS[0])})
    r = client.post("/api/v1/files/columns", files={"file": ("inv.xlsx", data, XLSX)})
    assert r.json()["layout"] is None and r.json()["sheet"] == "Inventory"
    assert all(not c["needs_review"] for c in r.json()["columns"])
