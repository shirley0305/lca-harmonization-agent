"""测试 Matrix 导入（#7 第二部分）：上传 → 存进 datapoint → 读活动清单。数字是虚构的。"""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from test_matrix_extract import STAGES, list_rows, make_xlsx, matrix_rows

from app.db import Base, get_session, make_engine
from app.main import app
from app.models import (
    Activity,
    EfMapping,
    ImpactCategory,
    LifeCycleStage,
    Process,
    ProcessLink,
    SourceFile,
)

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MATRIX = make_xlsx({"Cover": [["notes"]], "Matrix (T1) ISO": matrix_rows()})


@pytest.fixture
def engine():
    engine = make_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(
            ImpactCategory(
                code="gwp100", method="IPCC 2021", name="GWP100", unit="kg CO2-eq"
            )
        )
        s.commit()
    yield engine
    engine.dispose()


@pytest.fixture
def client(engine):
    def session_for_tests():
        with Session(engine) as s:
            yield s

    app.dependency_overrides[get_session] = session_for_tests
    yield TestClient(app)
    app.dependency_overrides.clear()


def new_datapoint(client) -> int:
    project = client.post("/api/v1/projects", json={"name": "Services"}).json()
    dp = client.post(
        f"/api/v1/projects/{project['id']}/datapoints", json={"name": "D1"}
    )
    return dp.json()["id"]


def upload(client, dp_id, data=MATRIX, filename="matrix.xlsx"):
    return client.post(
        f"/api/v1/datapoints/{dp_id}/files", files={"file": (filename, data, XLSX)}
    )


def set_stages(client, dp_id, stages):
    body = {
        "functional_unit": "1 m2 secured for one man-day",
        "reference_amount": 1000000,
        "reference_unit": "m2*man-day",
        "stages": stages,
        "impact_categories": ["gwp100"],
    }
    r = client.put(f"/api/v1/datapoints/{dp_id}/goal-scope", json=body)
    assert r.status_code == 200, r.text


def test_import_saves_activities_and_adopts_stages_when_none_set(client):
    dp = new_datapoint(client)
    r = upload(client, dp)
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["layout"] == "iso_matrix"
    assert s["activities"] == 4
    assert s["links"] == 2
    assert s["stages_adopted"] is True
    assert s["unmatched_stages"] == []
    assert s["reference_flow"]["conversion_factor"] == 500

    # 文件里的阶段写进了 Goal & Scope
    gs = client.get(f"/api/v1/datapoints/{dp}/goal-scope").json()
    assert gs["stages"] == STAGES

    acts = client.get(f"/api/v1/datapoints/{dp}/activities").json()
    assert [(a["name"], a["stage"], a["quantity"]) for a in acts] == [
        ("Laptop", "Pre-engagement", 0.5),
        ("Laptop", "Operations", 0.5),
        ("Electricity (laptop)", "Pre-engagement", 2.0),
        ("Waste (laptop)", "Demobilisation", 1.2),
    ]
    assert all(a["stage_id"] and a["process_id"] for a in acts)
    assert acts[0]["source_row"] == 7  # 能追溯回 Excel 行号
    # 单位标准化：样例里的单位本来就是标准写法
    assert [(a["std_quantity"], a["std_unit"]) for a in acts[2:]] == [
        (2.0, "kWh"),
        (1.2, "kg"),
    ]


def test_units_are_standardised_and_unknown_ones_reported(client):
    dp = new_datapoint(client)
    rows = matrix_rows(
        extra_rows=[
            ["Battery", "Wh", "input", 0, None, -500, 0, 0, 0, 0],
            ["Bus ride", "pax-km", "input", 0, None, 0, -12, 0, 0, 0],
            ["Mystery", "bananas", "input", 0, None, 0, -1, 0, 0, 0],
        ]
    )
    s = upload(client, dp, make_xlsx({"Matrix (T1) ISO": rows})).json()
    assert any("'bananas' (1)" in w for w in s["warnings"])
    acts = {
        a["name"]: a for a in client.get(f"/api/v1/datapoints/{dp}/activities").json()
    }
    assert (acts["Battery"]["quantity"], acts["Battery"]["unit"]) == (
        500,
        "Wh",
    )  # 原样保留
    assert (acts["Battery"]["std_quantity"], acts["Battery"]["std_unit"]) == (
        0.5,
        "kWh",
    )
    assert acts["Bus ride"]["std_unit"] == "person*km"
    assert (acts["Mystery"]["std_quantity"], acts["Mystery"]["std_unit"]) == (
        None,
        None,
    )


def test_processes_and_links_are_saved(client, engine):
    dp = new_datapoint(client)
    upload(client, dp)
    with Session(engine) as s:
        names = {p.id: p.name for p in s.scalars(select(Process))}
        assert sorted(names.values()) == sorted(STAGES)
        links = [
            (names[x.from_process_id], names[x.to_process_id])
            for x in s.scalars(select(ProcessLink))
        ]
        assert links == [
            ("Pre-engagement", "Operations"),
            ("Operations", "Demobilisation"),
        ]
        source = s.scalars(select(SourceFile)).one()
        assert source.kind == "matrix"
        assert source.profile["sheet"] == "Matrix (T1) ISO"
        assert source.profile["header_row"] == 2


def test_existing_stages_are_matched_by_name_ignoring_case(client):
    dp = new_datapoint(client)
    set_stages(client, dp, ["pre-engagement", "Mobilisation", "OPERATIONS"])
    s = upload(client, dp).json()
    assert s["stages_adopted"] is False
    assert s["unmatched_stages"] == ["Demobilisation"]
    assert any("Demobilisation" in w for w in s["warnings"])

    # 研究员定义的系统边界没被改
    gs = client.get(f"/api/v1/datapoints/{dp}/goal-scope").json()
    assert gs["stages"] == ["pre-engagement", "Mobilisation", "OPERATIONS"]

    acts = client.get(f"/api/v1/datapoints/{dp}/activities").json()
    waste = next(a for a in acts if a["name"] == "Waste (laptop)")
    assert waste["stage_id"] is None  # 对应不上：照样存，阶段留空
    assert waste["process_id"] is not None
    laptop = next(a for a in acts if a["stage"] == "Operations")
    assert laptop["stage_id"] is not None


def test_importing_the_same_file_again_replaces_it(client, engine):
    dp = new_datapoint(client)
    upload(client, dp)
    second = upload(client, dp).json()
    assert second["replaced"] is True
    # 还是 4 条活动、2 条链、1 个文件，过程复用（不重复）
    assert len(client.get(f"/api/v1/datapoints/{dp}/activities").json()) == 4
    with Session(engine) as s:
        assert len(s.scalars(select(SourceFile)).all()) == 1
        assert len(s.scalars(select(ProcessLink)).all()) == 2
        assert len(s.scalars(select(Process)).all()) == len(STAGES)


def test_a_file_with_another_name_is_added(client):
    dp = new_datapoint(client)
    upload(client, dp)
    second = upload(client, dp, filename="matrix_v2.xlsx").json()
    assert second["replaced"] is False
    assert len(client.get(f"/api/v1/datapoints/{dp}/activities").json()) == 8


def test_replacing_drops_processes_the_new_file_no_longer_has(client, engine):
    dp = new_datapoint(client)
    upload(client, dp)
    # 新版文件：去掉 Demobilisation 列（第 8 列），中间流只连前两个阶段
    rows = [r[:7] + r[8:] for r in matrix_rows()]
    smaller = make_xlsx({"Matrix (T1) ISO": rows})
    r = upload(client, dp, smaller)
    assert r.status_code == 201, r.text
    assert r.json()["replaced"] is True
    with Session(engine) as s:
        names = sorted(p.name for p in s.scalars(select(Process)))
    assert names == ["Operations", "Pre-engagement"]


def test_a_reviewed_import_is_not_replaced(client, engine):
    dp = new_datapoint(client)
    upload(client, dp)
    acts = client.get(f"/api/v1/datapoints/{dp}/activities").json()
    with Session(engine) as s:  # 模拟研究员已经审核过一条
        s.add(EfMapping(activity_id=acts[0]["id"], reviewed_at=datetime.now(UTC)))
        s.commit()
    r = upload(client, dp)
    assert r.status_code == 409
    assert r.json()["code"] == "import_has_reviews"
    # 什么都没改
    after = client.get(f"/api/v1/datapoints/{dp}/activities").json()
    assert [a["id"] for a in after] == [a["id"] for a in acts]


def test_editing_stages_keeps_ids_and_unlinks_removed_ones(client):
    dp = new_datapoint(client)
    upload(client, dp)
    before = {
        a["stage"]: a["stage_id"]
        for a in client.get(f"/api/v1/datapoints/{dp}/activities").json()
    }

    # 调换顺序、删掉 Demobilisation
    set_stages(client, dp, ["Operations", "Pre-engagement"])
    after = client.get(f"/api/v1/datapoints/{dp}/activities").json()
    by_stage = {a["stage"]: a["stage_id"] for a in after}
    assert by_stage["Operations"] == before["Operations"]  # 名字没变：同一行，id 不变
    assert by_stage["Pre-engagement"] == before["Pre-engagement"]
    assert by_stage["Demobilisation"] is None  # 被删掉的阶段：活动解开，不报错
    assert len(after) == 4  # 活动本身还在


def test_activity_list_matrix_is_imported_with_its_processes(client, engine):
    dp = new_datapoint(client)
    data = make_xlsx({"Demo C1 (ISO)": list_rows()})
    r = upload(client, dp, data, "demo.xlsx")
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["layout"] == "activity_list"
    assert (s["activities"], s["links"], s["reference_flow"]) == (4, 0, None)
    assert s["stages_adopted"] is True
    with Session(engine) as db:
        assert sorted(p.name for p in db.scalars(select(Process))) == [
            "Company inputs",
            "Contract specific",
        ]  # 过程名来自文件的 Process 列
    acts = client.get(f"/api/v1/datapoints/{dp}/activities").json()
    assert [a["stage"] for a in acts] == ["Organization Level (Overhead)"] * 2 + [
        "Contract Level"
    ] * 2
    assert all(a["stage_id"] and a["process_id"] for a in acts)


def test_activities_imported_before_standardisation_are_standardised_on_read(
    client, engine
):
    dp = new_datapoint(client)
    upload(client, dp)
    with Session(engine) as db:  # 模拟加单位标准化之前导入的记录
        for a in db.scalars(select(Activity)):
            a.std_quantity = a.std_unit = None
        db.commit()
    acts = client.get(f"/api/v1/datapoints/{dp}/activities").json()
    assert all(a["std_unit"] for a in acts)


def test_process_map_lists_processes_in_stage_order_with_flows_and_links(client):
    dp = new_datapoint(client)
    upload(client, dp)
    m = client.get(f"/api/v1/datapoints/{dp}/process-map").json()
    assert [s["name"] for s in m["stages"]] == STAGES
    assert [p["name"] for p in m["processes"]] == STAGES  # 按阶段顺序
    names = {p["id"]: p["name"] for p in m["processes"]}
    assert [
        (names[x["from_process_id"]], names[x["to_process_id"]]) for x in m["links"]
    ] == [
        ("Pre-engagement", "Operations"),
        ("Operations", "Demobilisation"),
    ]
    waste = next(f for f in m["flows"] if f["name"] == "Waste (laptop)")
    assert names[waste["process_id"]] == "Demobilisation"
    assert (waste["flow_type"], waste["quantity"], waste["unit"]) == (
        "output",
        1.2,
        "kg",
    )
    assert {f["mapping_status"] for f in m["flows"]} == {"not_matched"}


def test_process_map_puts_processes_without_a_stage_last(client):
    dp = new_datapoint(client)
    set_stages(client, dp, ["Operations", "Pre-engagement"])  # 没有 Demobilisation
    upload(client, dp)
    m = client.get(f"/api/v1/datapoints/{dp}/process-map").json()
    assert [p["name"] for p in m["processes"]] == [
        "Operations",
        "Pre-engagement",
        "Demobilisation",
    ]
    assert m["processes"][-1]["stage_id"] is None


def test_process_map_of_unknown_datapoint_is_404(client):
    r = client.get("/api/v1/datapoints/999/process-map")
    assert r.status_code == 404


def test_adding_a_stage_back_relinks_its_activities_and_process(client):
    dp = new_datapoint(client)
    upload(client, dp)
    set_stages(client, dp, ["Pre-engagement", "Operations"])  # 删掉 Demobilisation
    set_stages(client, dp, STAGES)  # 再加回来（新的一行阶段）
    acts = client.get(f"/api/v1/datapoints/{dp}/activities").json()
    assert all(a["stage_id"] for a in acts)
    m = client.get(f"/api/v1/datapoints/{dp}/process-map").json()
    assert all(p["stage_id"] for p in m["processes"])
    assert [p["name"] for p in m["processes"]] == STAGES  # 顺序也恢复


def test_reimport_moves_reused_processes_to_the_current_stages(client, engine):
    dp = new_datapoint(client)
    set_stages(client, dp, ["Pre-engagement", "Operations"])
    upload(client, dp)  # Demobilisation 对不上：过程没有阶段
    with Session(engine) as db:  # 模拟旧数据：阶段加回来了，但过程还没挂上
        db.add(LifeCycleStage(datapoint_id=dp, name="Demobilisation", seq=3))
        db.commit()
    upload(client, dp)  # 重新导入：复用的过程也要挂到当前阶段
    m = client.get(f"/api/v1/datapoints/{dp}/process-map").json()
    assert all(p["stage_id"] for p in m["processes"])


@pytest.mark.parametrize(
    ("data", "filename", "status", "code"),
    [
        (b"not excel", "x.xlsx", 422, "unreadable_file"),
        (make_xlsx({"Inventory": [["a"]]}), "x.xlsx", 422, "not_a_matrix"),
        # CSV 没有固定版式：要先在页面上确认列映射（#7 ①）
        (b"a,b\n1,2\n", "x.csv", 422, "needs_mapping"),
        (b"%PDF", "x.pdf", 422, "needs_mapping"),
    ],
    ids=["not-excel", "not-a-matrix", "csv", "pdf"],
)
def test_bad_files_give_a_clear_error_and_save_nothing(
    client, data, filename, status, code
):
    dp = new_datapoint(client)
    r = upload(client, dp, data, filename)
    assert r.status_code == status
    assert r.json()["code"] == code
    assert client.get(f"/api/v1/datapoints/{dp}/activities").json() == []


def test_unknown_datapoint_is_404(client):
    assert upload(client, 999).json()["code"] == "datapoint_not_found"
    r = client.get("/api/v1/datapoints/999/activities")
    assert r.status_code == 404


def test_too_large_file_is_413(client, monkeypatch):
    from app.api import files

    monkeypatch.setattr(files, "MAX_UPLOAD_BYTES", 10)
    dp = new_datapoint(client)
    r = upload(client, dp)
    assert r.status_code == 413
    assert r.json()["code"] == "file_too_large"


# ---- 删除某次导入 ----


def test_imported_files_are_listed_with_activity_counts(client):
    dp = new_datapoint(client)
    upload(client, dp)
    upload(client, dp, filename="matrix_v2.xlsx")
    files = client.get(f"/api/v1/datapoints/{dp}/files").json()
    assert [(f["filename"], f["activities"]) for f in files] == [
        ("matrix.xlsx", 4),
        ("matrix_v2.xlsx", 4),
    ]
    assert files[0]["layout"] == "iso_matrix"
    # 时间带时区（UTC），浏览器才能换算成本地时间
    assert files[0]["uploaded_at"].endswith(("Z", "+00:00"))


def test_deleting_an_import_removes_only_that_file(client, engine):
    dp = new_datapoint(client)
    upload(client, dp)
    second = upload(client, dp, filename="matrix_v2.xlsx").json()
    r = client.delete(f"/api/v1/datapoints/{dp}/files/{second['source_file_id']}")
    assert r.status_code == 200, r.text
    assert r.json()["activities_deleted"] == 4
    acts = client.get(f"/api/v1/datapoints/{dp}/activities").json()
    assert len(acts) == 4
    assert {a["source_file_id"] for a in acts} != {second["source_file_id"]}
    with Session(engine) as s:
        assert len(s.scalars(select(SourceFile)).all()) == 1
        assert len(s.scalars(select(ProcessLink)).all()) == 2
        # 过程还被第一个文件用着，不删
        assert len(s.scalars(select(Process)).all()) == len(STAGES)


def test_deleting_the_last_import_clears_processes_but_keeps_stages(client, engine):
    dp = new_datapoint(client)
    first = upload(client, dp).json()
    client.delete(f"/api/v1/datapoints/{dp}/files/{first['source_file_id']}")
    assert client.get(f"/api/v1/datapoints/{dp}/activities").json() == []
    assert client.get(f"/api/v1/datapoints/{dp}/files").json() == []
    with Session(engine) as s:
        assert s.scalars(select(Process)).all() == []
        # Goal & Scope 的阶段是研究员定的系统边界，不跟着删
        assert len(s.scalars(select(LifeCycleStage)).all()) == len(STAGES)


def test_a_reviewed_import_cannot_be_deleted(client, engine):
    dp = new_datapoint(client)
    first = upload(client, dp).json()
    acts = client.get(f"/api/v1/datapoints/{dp}/activities").json()
    with Session(engine) as s:
        s.add(EfMapping(activity_id=acts[0]["id"], reviewed_at=datetime.now(UTC)))
        s.commit()
    r = client.delete(f"/api/v1/datapoints/{dp}/files/{first['source_file_id']}")
    assert r.status_code == 409
    assert r.json()["code"] == "import_has_reviews"
    assert (
        "1 activities" in r.json()["message"]
        and "have been reviewed" in r.json()["message"]
    )
    assert len(client.get(f"/api/v1/datapoints/{dp}/activities").json()) == 4


def test_an_import_with_only_agent_suggestions_can_be_deleted(client, engine):
    """12/15：Agent 建议了、还没人审核的不挡删除（以前只要有建议就拒绝，提示的条数也不对）。"""
    dp = new_datapoint(client)
    first = upload(client, dp).json()
    acts = client.get(f"/api/v1/datapoints/{dp}/activities").json()
    with Session(engine) as s:
        s.add(EfMapping(activity_id=acts[0]["id"]))  # 只有建议，没审核
        s.commit()
    r = client.delete(f"/api/v1/datapoints/{dp}/files/{first['source_file_id']}")
    assert r.status_code == 200, r.text
    assert client.get(f"/api/v1/datapoints/{dp}/activities").json() == []
    with Session(engine) as s:
        assert s.scalars(select(EfMapping)).all() == []


def test_deleting_a_file_of_another_datapoint_is_404(client):
    dp1, dp2 = new_datapoint(client), new_datapoint(client)
    first = upload(client, dp1).json()
    r = client.delete(f"/api/v1/datapoints/{dp2}/files/{first['source_file_id']}")
    assert r.status_code == 404
    assert r.json()["code"] == "file_not_found"
    assert len(client.get(f"/api/v1/datapoints/{dp1}/activities").json()) == 4
    assert client.get("/api/v1/datapoints/999/files").status_code == 404
