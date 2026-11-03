"""测试 GHG scope（FR-35）：规则、研究员修改、热点按 GHG scope 分行、导出。名字取自真实 Matrix，数字是虚构的。"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import Base, get_session, make_engine
from app.ghg_scope import label, suggest
from app.main import app
from app.models import Activity, AuditLog
from tests.test_data_quality import build


@pytest.fixture
def engine():
    engine = make_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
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


# ---- 规则（名字和类别取自真实 Matrix）----


@pytest.mark.parametrize(
    ("name", "category", "unit", "code", "sure"),
    [
        ("Electricity (CCTV)", "Electricity (Service related)", "kWh", "2", True),
        ("Paper", "Materials and equipment (Office)", "kg", "3.1", True),
        ("Waste (laptop)", "Waste (Office)", "kg", "3.5", True),
        (
            "Transportation (Employee Commute) - Public Bus",
            "Transport (Employee Commute)",
            "person*km",
            "3.7",
            True,
        ),
        (
            "Transportation (To waste treatment facilities)",
            "Transport (Service related)",
            "metric ton*km",
            "3.5",
            True,
        ),
        (
            "Transport ICE embodied emissions",
            "Transport (Service related)",
            "kg",
            "3.2",
            True,
        ),
        (
            "Transport (Diesel) - Fuel consumption from company owned vehicle",
            "Transport (Service related)",
            "metric ton*km",
            "1",
            True,
        ),
        (
            "Fuel consumption from stationary combustion (Back up power generators)",
            "Materials and equipment (Office)",
            "kg",
            "1",
            True,
        ),
        # 数据里没写车是不是公司的：先归 Scope 3，标为拿不准
        (
            "Transport (ICE) - Meeting with client",
            "Transport (Service related)",
            "person*km",
            "3.6",
            False,
        ),
        (
            "Transport (ICE) - to client site",
            "Transport (Service related)",
            "metric ton*km",
            "3.4",
            False,
        ),
    ],
)
def test_rules(name, category, unit, code, sure):
    g = suggest(name, category, unit)
    assert (g.code, g.sure) == (code, sure)
    assert g.reason


def test_no_scope_before_classification():
    assert suggest("Laptop", None, "unit") is None


def test_labels():
    assert label("2") == "Scope 2 · Purchased electricity"
    assert label("3.7") == "Scope 3 · 7 Employee commuting"


# ---- 接口 ----


def classify(engine, dp: int) -> dict[str, int]:
    """给 build() 的活动配上类别，返回 名字 → id。"""
    cats = {
        "Electricity": "Electricity (Office)",
        "Laptop": "Materials and equipment (Office)",
        "Commute": "Transport (Employee Commute)",
        "Stationery": "Materials and equipment (Office)",
    }
    with Session(engine) as s:
        ids = {}
        for a in s.scalars(select(Activity).where(Activity.datapoint_id == dp)):
            a.category = cats.get(a.raw_name)
            ids[a.raw_name] = a.id
        s.commit()
    return ids


def test_activities_carry_their_ghg_scope(client, engine):
    dp = build(engine)
    classify(engine, dp)
    rows = {
        a["name"]: a["ghg_scope"]
        for a in client.get(f"/api/v1/datapoints/{dp}/activities").json()
    }
    assert rows["Electricity"]["code"] == "2"
    assert rows["Commute"]["label"] == "Scope 3 · 7 Employee commuting"
    assert rows["Laptop"]["by"] == "rule"
    assert rows["Paper"] is None  # 还没分类


def test_researcher_changes_and_resets_a_scope(client, engine):
    dp = build(engine)
    ids = classify(engine, dp)
    url = f"/api/v1/activities/{ids['Laptop']}/ghg-scope"
    r = client.put(url, json={"code": "3.2"})
    assert r.status_code == 200, r.text
    assert r.json()["ghg_scope"]["code"] == "3.2"
    assert r.json()["ghg_scope"]["by"] == "researcher"
    with Session(engine) as s:
        log = s.scalars(
            select(AuditLog).where(AuditLog.action == "set_ghg_scope")
        ).all()
        assert [x.after for x in log] == [{"ghg_scope": "3.2"}]
    r = client.put(url, json={"code": None})  # 回到规则建议
    assert r.json()["ghg_scope"] == {
        "code": "3.1",
        "label": "Scope 3 · 1 Purchased goods and services",
        "reason": r.json()["ghg_scope"]["reason"],
        "sure": True,
        "by": "rule",
    }
    assert client.put(url, json={"code": "4"}).status_code == 422
    assert (
        client.put("/api/v1/activities/999/ghg-scope", json={"code": "1"}).status_code
        == 404
    )
    options = client.get("/api/v1/ghg-scopes").json()
    assert options[0] == {"code": "1", "label": "Scope 1 · Direct emissions"}
    assert len(options) == 17  # Scope 1、2 + Scope 3 的 15 类


def test_hotspots_by_ghg_scope_add_up_to_the_total(client, engine):
    dp = build(engine)
    classify(engine, dp)
    data = client.get(f"/api/v1/datapoints/{dp}/interpretation").json()
    ghg = data["ghg"]
    # 每功能单位：Electricity 5（Scope 2）、Laptop 20 + Stationery 10 = 30（3.1）、Commute 5（3.7）
    assert ghg["categories"] == [
        "Scope 2 · Purchased electricity",
        "Scope 3 · 1 Purchased goods and services",
        "Scope 3 · 7 Employee commuting",
    ]
    by_row = {}
    for c in ghg["cells"]:
        by_row[c["category"]] = by_row.get(c["category"], 0) + c["value"]
    assert by_row["Scope 3 · 1 Purchased goods and services"] == pytest.approx(30)
    assert sum(by_row.values()) == pytest.approx(data["total"])


def test_export_has_the_ghg_scope(client, engine):
    dp = build(engine)
    classify(engine, dp)
    data = client.get(
        f"/api/v1/datapoints/{dp}/export?format=json&allow_open=true"
    ).json()  # Paper 没审核
    scopes = {a["flow"]: a["ghg_scope"] for a in data["activities"]}
    assert scopes["Electricity"] == "Scope 2 · Purchased electricity"
    assert scopes["Paper"] is None


def test_changing_the_category_returns_the_new_ghg_scope(client, engine):
    dp = build(engine)
    ids = classify(engine, dp)
    r = client.patch(
        f"/api/v1/activities/{ids['Laptop']}", json={"category": "Waste (Office)"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["ghg_scope"]["code"] == "3.5"  # 废物
    r = client.patch(f"/api/v1/activities/{ids['Laptop']}", json={"category": None})
    assert r.json()["ghg_scope"] is None
