"""自动发现数据问题（FR-16）的测试：读文件时的问题、现算的检查、确认 / 撤销确认。

用现场生成的小 ISO 矩阵（结构照专家的表，数字虚构），里面故意放了几种真实文件里出现过的问题：
- Waste (laptop)：输出 flow 在自己的 I/O 列上是 +1（应为 −1）——专家矩阵里有 11 行这样写反
- Electricity (printer)：输入在 Operations 阶段是正数（应为负）——真实文件里见过（废水一行符号写反）
- Electricity (scrubber)：用电却按小时计——专家文件里那条行错位
- Laptop 在同一阶段出现两次；Mystery item 没有单位
"""

# ruff: noqa: F811
# ↑ 测试环境 client 写在 test_api_mappings.py，导入后 pytest 按参数名交给下面的测试

from types import SimpleNamespace

from conftest import TEST_USER
from sqlalchemy import select
from test_api_inventory import new_datapoint
from test_api_mappings import client  # noqa: F401
from test_matrix_extract import STAGES, make_xlsx
from test_report_extract import REPORT, send

from app.api.runs import get_session_factory
from app.auth import current_user
from app.main import app
from app.matrix_extract import _check_io_column, _io_columns, extract_matrix
from app.models import Activity, UserRole

IO_FLOWS = ["Laptop", "Waste (laptop)", "Electricity (printer)"]
ABOVE = [None] * 5 + ["Primary Processes", None, None, None, "I/O Processes"]
HEADER = ["Matrix A", "Unit", "Input/Output/Intermediate", "FU", None, *STAGES, "Conversion", *IO_FLOWS]  # fmt: skip


def row(name, unit, kind, stages, io=(0, 0, 0), fu=0, conversion=0):
    return [name, unit, kind, fu, None, *stages, conversion, *io]


ROWS = [
    ABOVE,
    HEADER,
    row(
        "Service in m2*man-day",
        "m2*man-day",
        "intermediate",
        (0, 0, 0),
        fu=1,
        conversion=500,
    ),
    row("Laptop", "unit", "input", (-1, 0, 0), io=(1, 0, 0)),  # 第 4 行：正常
    row(
        "Waste (laptop)", "kg", "output", (0, 0, 1.2), io=(0, 1, 0)
    ),  # 第 5 行：I/O 列写反
    row(
        "Electricity (printer)", "kWh", "input", (-2, 3, 0), io=(0, 0, 1)
    ),  # 第 6 行：阶段列写反
    row("Electricity (scrubber)", "h", "input", (-5, 0, 0)),  # 第 7 行：用电按小时
    row("Laptop", "unit", "input", (-2, 0, 0), io=(1, 0, 0)),  # 第 8 行：同阶段重复
    row("Mystery item", None, "input", (-1, 0, 0)),  # 第 9 行：没有单位
    ["Scaling Factor"],
]
MATRIX = make_xlsx({"Matrix (T1) ISO": ROWS})


# ---------- 读文件时 ----------


def test_signs_written_the_wrong_way_round_are_recorded_against_their_rows():
    m = extract_matrix(MATRIX)
    issues = {(i.source_row, i.type) for i in m.issues}
    assert issues == {(5, "sign"), (6, "sign")}
    texts = " ".join(i.message for i in m.issues)
    assert "own I/O column is 1" in texts and "unexpected sign in 'Operations'" in texts
    # 同样的说明也在导入结果的提示里（只显示一次）
    assert any("own I/O column" in w for w in m.warnings)


def test_inputs_are_positive_and_outputs_negative_in_their_own_io_column():
    io = _io_columns(HEADER, ABOVE)
    assert io == {"laptop": 9, "waste (laptop)": 10, "electricity (printer)": 11}

    class Result:
        def __init__(self):
            self.issues = []

        def flag(self, *args):
            self.issues.append(args)

    r = Result()
    _check_io_column(r, ROWS[3], 4, "Laptop", "input", io)  # +1：对
    _check_io_column(r, ROWS[4], 5, "Waste (laptop)", "output", io)  # +1：错
    _check_io_column(
        r, ROWS[6], 7, "Electricity (scrubber)", "input", io
    )  # 没有自己的列：不查
    assert [a[0] for a in r.issues] == [5]


# ---------- 接口：导入后能看到、能确认 ----------


def checks(client, dp):
    r = client.get(f"/api/v1/datapoints/{dp}/data-checks")
    assert r.status_code == 200, r.text
    return r.json()


def by_type(body):
    out: dict[str, list[str]] = {}
    for i in body["issues"]:
        if not i["dismissed"]:
            out.setdefault(i["type"], []).append(i["activity"])
    return {k: sorted(v) for k, v in out.items()}


def import_matrix(client):
    dp = new_datapoint(client)
    r = client.post(
        f"/api/v1/datapoints/{dp}/files", files={"file": ("m.xlsx", MATRIX)}
    )
    assert r.status_code == 201, r.text
    return dp


def test_issues_found_when_reading_and_by_the_live_checks_are_listed(client):
    dp = import_matrix(client)
    body = checks(client, dp)
    assert by_type(body) == {
        # 第 6 行在两个阶段各是一条活动，只有写反的 Operations 那条挂
        "sign": ["Electricity (printer)", "Waste (laptop)"],
        "name_unit": ["Electricity (scrubber)"],
        "duplicate": ["Laptop", "Laptop"],
        "unknown_unit": ["Mystery item"],
    }
    assert body["open"] == 6 and body["dismissed"] == 0
    printer = next(
        i for i in body["issues"] if i["activity"] == "Electricity (printer)"
    )
    assert printer["stage"] == "Operations"
    scrubber = next(i for i in body["issues"] if i["type"] == "name_unit")
    assert scrubber["title"] == "Name and unit do not match"
    assert scrubber["source_row"] == 7 and "row may be shifted" in scrubber["message"]


def test_an_energy_amount_matched_to_a_non_energy_factor_is_flagged(client):
    dp = import_matrix(client)
    r = client.post(f"/api/v1/datapoints/{dp}/runs", json={"kind": "match"})
    assert r.status_code == 202
    acts = {a["id"]: a for a in client.get(f"/api/v1/datapoints/{dp}/activities").json()}  # fmt: skip
    rows = client.get(f"/api/v1/datapoints/{dp}/mappings").json()
    printer = next(m for m in rows if acts[m["activity_id"]]["name"] == "Electricity (printer)")  # fmt: skip
    water = client.get("/api/v1/factors?q=tap water").json()[0]  # kg：不是能源
    client.patch(
        f"/api/v1/mappings/{printer['id']}",
        json={"action": "choose", "factor_id": water["id"]},
    )
    assert "Electricity (printer)" in by_type(checks(client, dp))["factor_kind"]


def test_a_problem_can_be_dismissed_with_a_note_and_reopened(client):
    dp = import_matrix(client)
    body = checks(client, dp)
    waste = next(i for i in body["issues"] if i["activity"] == "Waste (laptop)")
    scrub = next(i for i in body["issues"] if i["type"] == "name_unit")
    url = f"/api/v1/activities/{waste['activity_id']}/data-checks/sign"

    missing = client.put(url, json={"dismissed": True})
    assert missing.status_code == 422 and missing.json()["code"] == "note_required"
    ok = client.put(url, json={"dismissed": True, "note": "Checked with the expert"})
    assert ok.status_code == 200 and ok.json()["open"] == 5
    # 现算的检查也能确认；确认的排在最后
    client.put(
        f"/api/v1/activities/{scrub['activity_id']}/data-checks/name_unit",
        json={"dismissed": True, "note": "The scrubber's power is per hour here"},
    )
    body = checks(client, dp)
    assert body["open"] == 4 and body["dismissed"] == 2
    assert [i["dismissed"] for i in body["issues"]][-2:] == [True, True]
    log = client.get(f"/api/v1/datapoints/{dp}/audit-log").json()
    assert any(
        e["action"] == "dismiss_data_check"
        and e["after"]["note"] == "Checked with the expert"
        for e in log
    )

    # 撤销确认：又回到未确认
    again = client.put(url, json={"dismissed": False})
    assert again.json()["open"] == 5
    client.put(
        f"/api/v1/activities/{scrub['activity_id']}/data-checks/name_unit",
        json={"dismissed": False},
    )
    assert checks(client, dp)["open"] == 6

    # 没有这类问题、不认识的类型
    laptop = next(i for i in body["issues"] if i["activity"] == "Laptop")
    nothing = client.put(
        f"/api/v1/activities/{laptop['activity_id']}/data-checks/sign",
        json={"dismissed": True, "note": "x"},
    )
    assert nothing.status_code == 409
    unknown = client.put(url.replace("/sign", "/colour"), json={"dismissed": True, "note": "x"})  # fmt: skip
    assert unknown.status_code == 422


def test_reviewers_can_dismiss_too(client):
    dp = import_matrix(client)
    issue = checks(client, dp)["issues"][0]
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(
        id=None, name="rex", email="rex@example.com",
        role=UserRole.REVIEWER, must_change_password=False,
    )  # fmt: skip
    r = client.put(
        f"/api/v1/activities/{issue['activity_id']}/data-checks/{issue['type']}",
        json={"dismissed": True, "note": "Looked at it"},
    )
    app.dependency_overrides[current_user] = lambda: TEST_USER
    assert r.status_code == 200


def test_ranges_in_a_word_report_are_flagged_as_estimated(client):
    dp = new_datapoint(client)
    assert client.post(f"/api/v1/datapoints/{dp}/files", files=send(REPORT)).status_code == 201  # fmt: skip
    estimated = [
        i for i in checks(client, dp)["issues"] if i["type"] == "estimated_quantity"
    ]
    assert [(i["activity"], i["process"]) for i in estimated] == [
        ("Electricity", "Milling")  # 50-70 → 60；Filtration 的 Electricity 是 10，不挂
    ]
    assert "midpoint 60" in estimated[0]["message"]


def test_activities_imported_before_units_were_standardised_are_not_flagged(client):
    # 10/16 前导入的活动 std_unit 是空的（用户本机 “Pro test” 26 条全被误报为单位认不出）
    dp = import_matrix(client)
    with app.dependency_overrides[get_session_factory]()() as session:
        for a in session.scalars(select(Activity).where(Activity.datapoint_id == dp)):
            a.std_unit = None
        session.commit()
    body = checks(client, dp)
    assert by_type(body)["unknown_unit"] == ["Mystery item"]  # 只有真的没有单位的那条
    assert by_type(body)["name_unit"] == ["Electricity (scrubber)"]


def test_unknown_datapoint(client):
    assert client.get("/api/v1/datapoints/999/data-checks").status_code == 404
