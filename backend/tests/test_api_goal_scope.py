"""测试项目 / datapoint / Goal & Scope 接口（M0）：每个测试一个全新的内存数据库。"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import Base, get_session, make_engine
from app.main import app
from app.models import ImpactCategory, LifeCycleStage, SourceFile, SourceKind

CATEGORIES = [
    ("gwp100", "IPCC 2021", "climate change: GWP100", "kg CO2-eq"),
    ("ced_total", "CED", "cumulative energy demand: total", "MJ-Eq"),
    ("recipe_h_water_use", "ReCiPe 2016 (H)", "water use", "m3"),
]

GOOD = {
    "goal": "Carbon footprint of a security service contract",
    "functional_unit": "1 m2 of site secured for one man-day",
    "reference_amount": 1000000,
    "reference_unit": "m2*man-day",
    "stages": ["Pre-engagement", "Mobilisation", "Operations", "Demobilisation"],
    "cut_off_rule": "Flows below 1% of mass excluded",
    "time_period": "2025-01 to 2025-12",
    "geography": "Singapore",
    "impact_categories": ["gwp100", "ced_total"],
}


@pytest.fixture
def client():
    """把接口用的数据库换成内存数据库（dependency_overrides = 依赖注入的“替身”）。"""
    # StaticPool：所有会话共用同一个内存数据库连接（否则每次连接都是一个新的空库）
    # check_same_thread=False：接口在后台线程里运行，要允许别的线程用这个连接
    engine = make_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add_all(
            ImpactCategory(code=c, method=m, name=n, unit=u)
            for c, m, n, u in CATEGORIES
        )
        s.commit()

    def session_for_tests():
        with Session(engine) as s:
            yield s

    app.dependency_overrides[get_session] = session_for_tests
    yield TestClient(app)
    app.dependency_overrides.clear()
    engine.dispose()


def new_datapoint(client) -> int:
    project = client.post("/api/v1/projects", json={"name": "Security services"}).json()
    dp = client.post(
        f"/api/v1/projects/{project['id']}/datapoints", json={"name": "L5"}
    )
    return dp.json()["id"]


# ---- 项目和 datapoint ----


def test_project_created_at_is_returned_as_utc(client):
    client.post("/api/v1/projects", json={"name": "Security services"})
    assert client.get("/api/v1/projects").json()[0]["created_at"].endswith("Z")


def test_create_and_list_projects_and_datapoints(client):
    r = client.post("/api/v1/projects", json={"name": "  Security services  "})
    assert r.status_code == 201
    project = r.json()
    assert project["name"] == "Security services"  # 前后空格去掉
    assert project["datapoint_count"] == 0

    r = client.post(f"/api/v1/projects/{project['id']}/datapoints", json={"name": "L5"})
    assert r.status_code == 201
    assert r.json()["goal_scope_complete"] is False  # 新建时还没填 Goal & Scope

    assert client.get("/api/v1/projects").json()[0]["datapoint_count"] == 1
    names = [
        d["name"]
        for d in client.get(f"/api/v1/projects/{project['id']}/datapoints").json()
    ]
    assert names == ["L5"]


def test_blank_name_is_rejected(client):
    r = client.post("/api/v1/projects", json={"name": "   "})
    assert r.status_code == 422
    assert r.json()["code"] == "invalid_input"


def test_missing_name_uses_the_common_error_format(client):
    r = client.post("/api/v1/projects", json={})
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "invalid_input"
    assert body["message"].startswith("name")
    assert body["errors"][0]["field"] == "name"


def test_datapoint_of_unknown_project_is_404(client):
    r = client.post("/api/v1/projects/999/datapoints", json={"name": "x"})
    assert r.status_code == 404
    assert r.json()["code"] == "project_not_found"
    assert client.get("/api/v1/projects/999/datapoints").status_code == 404


# ---- Goal & Scope ----


def test_impact_categories_are_listed(client):
    codes = [c["code"] for c in client.get("/api/v1/impact-categories").json()]
    assert codes == ["gwp100", "ced_total", "recipe_h_water_use"]


def test_new_datapoint_has_empty_goal_scope(client):
    dp = new_datapoint(client)
    gs = client.get(f"/api/v1/datapoints/{dp}/goal-scope").json()
    assert gs["functional_unit"] is None
    assert gs["stages"] == [] and gs["impact_categories"] == []
    assert gs["complete"] is False


def test_save_and_read_back_goal_scope(client):
    dp = new_datapoint(client)
    r = client.put(f"/api/v1/datapoints/{dp}/goal-scope", json=GOOD)
    assert r.status_code == 200
    assert r.json()["complete"] is True

    gs = client.get(f"/api/v1/datapoints/{dp}/goal-scope").json()
    assert gs["stages"] == GOOD["stages"]  # 顺序保持不变
    assert gs["impact_categories"] == ["gwp100", "ced_total"]
    assert gs["reference_amount"] == 1000000
    # datapoint 列表里也显示“已填完”
    project_id = client.get("/api/v1/projects").json()[0]["id"]
    assert client.get(f"/api/v1/projects/{project_id}/datapoints").json()[0][
        "goal_scope_complete"
    ]


def test_saving_again_replaces_stages_in_the_new_order(client):
    dp = new_datapoint(client)
    client.put(f"/api/v1/datapoints/{dp}/goal-scope", json=GOOD)
    changed = {**GOOD, "stages": ["Operations", "Pre-engagement", "Conversion check"]}
    r = client.put(f"/api/v1/datapoints/{dp}/goal-scope", json=changed)
    assert r.status_code == 200
    assert r.json()["stages"] == ["Operations", "Pre-engagement", "Conversion check"]


def test_stages_are_stored_with_their_order(client):
    dp = new_datapoint(client)
    client.put(f"/api/v1/datapoints/{dp}/goal-scope", json=GOOD)
    session = next(app.dependency_overrides[get_session]())
    rows = session.query(LifeCycleStage).order_by(LifeCycleStage.seq).all()
    assert [(s.seq, s.name) for s in rows] == list(enumerate(GOOD["stages"], start=1))


def test_optional_text_left_blank_is_saved_as_empty(client):
    dp = new_datapoint(client)
    r = client.put(
        f"/api/v1/datapoints/{dp}/goal-scope",
        json={**GOOD, "goal": "  ", "cut_off_rule": None, "geography": ""},
    )
    assert r.status_code == 200
    body = r.json()
    assert (
        body["goal"] is None
        and body["cut_off_rule"] is None
        and body["geography"] is None
    )


@pytest.mark.parametrize(
    ("change", "code", "field"),
    [
        ({"functional_unit": ""}, "invalid_input", "functional_unit"),
        ({"functional_unit": "   "}, "invalid_input", "functional_unit"),
        ({"reference_amount": 0}, "invalid_input", "reference_amount"),
        ({"reference_unit": ""}, "invalid_input", "reference_unit"),
        ({"stages": ["Operations", " "]}, "invalid_input", "stages"),
        ({"stages": ["Operations", "operations"]}, "invalid_input", "stages"),
        ({"impact_categories": []}, "invalid_input", "impact_categories"),
        ({"impact_categories": ["gwp100", "nope"]}, "unknown_impact_category", None),
    ],
    ids=[
        "no-functional-unit",
        "blank-functional-unit",
        "zero-reference-amount",
        "no-reference-unit",
        "blank-stage",
        "duplicate-stage",
        "no-impact-category",
        "unknown-impact-category",
    ],
)
def test_invalid_goal_scope_is_rejected(client, change, code, field):
    dp = new_datapoint(client)
    r = client.put(f"/api/v1/datapoints/{dp}/goal-scope", json={**GOOD, **change})
    assert r.status_code == 422
    assert r.json()["code"] == code
    if field:
        assert r.json()["message"].startswith(field)
    # 被拒绝时什么都不保存
    assert client.get(f"/api/v1/datapoints/{dp}/goal-scope").json()["complete"] is False


def test_goal_scope_of_unknown_datapoint_is_404(client):
    assert client.get("/api/v1/datapoints/999/goal-scope").status_code == 404
    r = client.put("/api/v1/datapoints/999/goal-scope", json=GOOD)
    assert r.status_code == 404
    assert r.json()["code"] == "datapoint_not_found"


def test_stages_can_be_left_empty_until_a_file_is_imported(client):
    """系统边界可以先空着：第 ② 步导入 Matrix 时采用文件里的阶段（见 test_api_inventory）。"""
    dp = new_datapoint(client)
    r = client.put(f"/api/v1/datapoints/{dp}/goal-scope", json={**GOOD, "stages": []})
    assert r.status_code == 200
    body = r.json()
    assert body["stages"] == [] and body["functional_unit"] == GOOD["functional_unit"]
    assert body["complete"] is False  # 还没有系统边界
    no_field = {k: v for k, v in GOOD.items() if k != "stages"}
    assert (
        client.put(f"/api/v1/datapoints/{dp}/goal-scope", json=no_field).status_code
        == 200
    )


def test_the_conversion_factor_of_an_imported_file_is_offered(client):
    dp = new_datapoint(client)
    assert (
        client.get(f"/api/v1/datapoints/{dp}/goal-scope").json()["file_reference"]
        is None
    )
    session = next(app.dependency_overrides[get_session]())
    session.add(
        SourceFile(
            datapoint_id=dp,
            filename="matrix.xlsx",
            kind=SourceKind.MATRIX,
            profile={
                "reference_flow": {
                    "name": "Security service",
                    "unit": "unit",
                    "conversion_factor": 2500.0,
                }
            },
        )
    )
    session.commit()
    ref = client.get(f"/api/v1/datapoints/{dp}/goal-scope").json()["file_reference"]
    assert ref == {
        "filename": "matrix.xlsx",
        "flow_name": "Security service",
        "conversion_factor": 2500.0,
    }
