"""测试分摊（10/26）：全组织一年的总量按 这份研究的人日 ÷ 全组织年人日 算进结果。

数字是虚构的，手算写在注释里（照专业服务 Matrix 的结构：Organization Level 是全公司一年，
Contract Level 是这份合同）。
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from test_matrix_extract import list_rows, make_xlsx

from app.db import Base, get_session, make_engine
from app.export import build_export
from app.lcia import calculate
from app.main import app
from app.matrix_extract import extract_matrix
from app.models import (
    Activity,
    Datapoint,
    EfMapping,
    EmissionFactor,
    FactorImpact,
    FactorSource,
    ImpactCategory,
    LifeCycleStage,
    MappingStatus,
)
from app.sensitivity import flow_sensitivity

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ORG, CONTRACT = "Organization Level (Overhead)", "Contract Level"

# 手算：全公司一年 Electricity 1200 kWh × 0.5 + Water 30.5 m3 × 1.0 = 630.5 kg/年
#       份额 25 ÷ 1000 人日 = 2.5% → 算给这份合同 15.7625 kg
#       合同 Laptop 0.1 × 200 + Waste 0.2 kg × 2 = 20.4 kg
#       每人日（参考流 25 人日）= (15.7625 + 20.4) ÷ 25 = 1.4465
#       = 公司每人日 630.5 ÷ 1000 + 合同每人日 20.4 ÷ 25 = 0.6305 + 0.816
HAND_PER_MAN_DAY = 1.4465
FACTORS = {  # 活动名 → (因子单位, GWP)
    "Electricity": ("kWh", 0.5),
    "Water": ("m3", 1.0),
    "Laptop": ("unit", 200.0),
    "Waste (Laptop)": ("kg", 2.0),
}


def allocation_rows(year=1000, contract=25):
    """专业服务 Matrix 的 Further Analysis 里分摊用的两行（标签在 H 列，数在 I 列）。"""
    return list_rows() + [
        [None] * 7 + ["Total man-days/year", year],
        [None, None, None, None, None, 2, CONTRACT, "Total emissions/contract"],
        [None] * 7 + ["Total man-days/contract", contract],
    ]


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
    r = client.post(f"/api/v1/projects/{project['id']}/datapoints", json={"name": "C1"})
    return r.json()["id"]


def upload(client, dp, rows):
    return client.post(
        f"/api/v1/datapoints/{dp}/files",
        files={"file": ("pro.xlsx", make_xlsx({"Demo C1 (ISO)": rows}), XLSX)},
    )


def goal_scope(client, dp, **extra):
    body = {
        "functional_unit": "1 man-day of service",
        "reference_amount": 25,
        "reference_unit": "man-day",
        "stages": [ORG, CONTRACT],
        "impact_categories": ["gwp100"],
    } | extra
    return client.put(f"/api/v1/datapoints/{dp}/goal-scope", json=body)


def approve_all(engine, dp):
    """给每条活动建因子并标为研究员已接受。"""
    with Session(engine) as s:
        source = FactorSource(name="Test", version="1")
        gwp = s.scalar(select(ImpactCategory))
        for i, a in enumerate(
            s.scalars(select(Activity).where(Activity.datapoint_id == dp))
        ):
            unit, value = FACTORS[a.raw_name]
            f = EmissionFactor(code=f"F{i}", source=source, name=a.raw_name, unit=unit)
            s.add(f)
            s.flush()
            s.add(FactorImpact(factor_id=f.id, impact_category_id=gwp.id, value=value))
            s.add(
                EfMapping(
                    activity_id=a.id,
                    chosen_factor_id=f.id,
                    status=MappingStatus.APPROVED,
                )
            )
        s.commit()


def imported(client, engine) -> int:
    dp = new_datapoint(client)
    assert upload(client, dp, allocation_rows()).status_code == 201
    assert goal_scope(client, dp).status_code == 200
    approve_all(engine, dp)
    return dp


# ---- 读文件 ----


def test_the_allocation_is_read_from_further_analysis():
    r = extract_matrix(make_xlsx({"Demo C1 (ISO)": allocation_rows()}))
    a = r.allocation
    assert (a.stage, a.amount, a.total, a.basis) == (ORG, 25, 1000, "man-days")
    # 合同人日 = 1 份合同有几个功能单位（人日）：Goal & Scope 页据此提示参考流数量
    assert r.reference_flow.conversion_factor == 25
    assert r.reference_flow.unit == "man-days"
    assert len(r.flows) == 4 and r.warnings == []  # 汇总表里的行不当成活动


def test_an_incomplete_allocation_is_reported_not_guessed():
    rows = allocation_rows(contract="#REF!")
    r = extract_matrix(make_xlsx({"Demo C1 (ISO)": rows}))
    assert r.allocation is None and r.reference_flow is None
    assert any("Total man-days/contract" in w for w in r.warnings)
    assert any("not allocated" in w for w in r.warnings)


# ---- 导入 ----


def test_import_puts_the_allocation_on_the_organisation_stage(client, engine):
    dp = new_datapoint(client)
    r = upload(client, dp, allocation_rows())
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["allocation_applied"] is True
    assert s["allocation"] == {
        "stage": ORG,
        "amount": 25,
        "total": 1000,
        "basis": "man-days",
    }
    with Session(engine) as db:
        stages = {st.name: st for st in db.scalars(select(LifeCycleStage))}
        assert stages[ORG].allocation_share == pytest.approx(0.025)
        assert stages[CONTRACT].allocation_share == 1.0  # 合同本身不分摊


def test_import_keeps_an_allocation_the_researcher_already_set(client):
    dp = new_datapoint(client)
    alloc = [{"stage": ORG, "amount": 30, "total": 1200, "basis": "man-days"}]
    assert goal_scope(client, dp, allocations=alloc).status_code == 200
    s = upload(client, dp, allocation_rows()).json()
    assert s["allocation_applied"] is False
    assert any("kept the goal and scope" in w for w in s["warnings"])
    got = client.get(f"/api/v1/datapoints/{dp}/goal-scope").json()["allocations"]
    assert (got[0]["amount"], got[0]["total"]) == (30, 1200)


# ---- Goal & Scope 接口 ----


def test_goal_scope_shows_saves_and_clears_allocations(client):
    dp = new_datapoint(client)
    upload(client, dp, allocation_rows())
    got = goal_scope(client, dp).json()  # 不带 allocations = 保持原样（旧页面）
    assert got["allocations"] == [
        {
            "stage": ORG,
            "amount": 25,
            "total": 1000,
            "basis": "man-days",
            "share": 0.025,
        }
    ]
    alloc = [{"stage": ORG.upper(), "amount": 50, "total": 1000}]  # 名字不分大小写
    got = goal_scope(client, dp, allocations=alloc).json()
    assert got["allocations"][0]["share"] == 0.05
    assert got["allocations"][0]["basis"] is None
    assert goal_scope(client, dp, allocations=[]).json()["allocations"] == []


@pytest.mark.parametrize(
    "alloc",
    [
        [{"stage": "Nowhere", "amount": 1, "total": 10}],  # 不是阶段
        [{"stage": ORG, "amount": 1, "total": 0}],  # 除数为 0
        [{"stage": ORG, "amount": -1, "total": 10}],  # 负数
        [{"stage": ORG, "amount": 1, "total": 10}] * 2,  # 同一阶段两次
    ],
)
def test_bad_allocations_are_rejected(client, alloc):
    dp = new_datapoint(client)
    assert goal_scope(client, dp, allocations=alloc).status_code == 422


# ---- 计算、敏感性、导出 ----


def test_results_count_only_the_allocated_share(client, engine):
    dp = imported(client, engine)
    r = client.get(f"/api/v1/datapoints/{dp}/results").json()
    assert r["categories"][0]["per_fu"] == pytest.approx(HAND_PER_MAN_DAY, rel=1e-9)
    flows = {
        f["name"]: f for st in r["stages"] for p in st["processes"] for f in p["flows"]
    }
    assert flows["Electricity"]["allocation_share"] == pytest.approx(0.025)
    # 1200 × 0.5 × 2.5% ÷ 25 = 0.6 kg 每人日
    assert flows["Electricity"]["impacts"]["gwp100"] == pytest.approx(0.6)
    assert flows["Laptop"]["allocation_share"] == 1.0
    assert flows["Laptop"]["impacts"]["gwp100"] == pytest.approx(20 / 25)


def test_without_an_allocation_the_yearly_totals_count_in_full(client, engine):
    dp = imported(client, engine)
    goal_scope(client, dp, allocations=[])
    r = client.get(f"/api/v1/datapoints/{dp}/results").json()
    assert r["categories"][0]["per_fu"] == pytest.approx((630.5 + 20.4) / 25)


def test_sensitivity_uses_the_same_allocated_share(client, engine):
    dp = imported(client, engine)
    with Session(engine) as s:
        result = calculate(s, s.get(Datapoint, dp))
        flow = next(f for f in result.flows if f.activity.raw_name == "Electricity")
        current = flow_sensitivity(s, result, flow).options[0]
        assert current.current
        assert current.results["gwp100"].flow_value == pytest.approx(
            flow.impacts["gwp100"]
        )
        assert current.results["gwp100"].change == pytest.approx(0)


def test_export_states_the_allocation(client, engine):
    dp = imported(client, engine)
    with Session(engine) as s:
        data = build_export(s, s.get(Datapoint, dp))
    gs = data["summary"]["goal_and_scope"]
    assert gs["allocation"][0]["share"] == pytest.approx(0.025)
    assert any("2.5000%" in t for t in data["summary"]["limitations"])
    electricity = next(r for r in data["lcia"] if r["flow"] == "Electricity")
    assert electricity["allocation_share"] == pytest.approx(0.025)


# ---- 12/15：分摊在过程图图例里也要看得到 ----


def test_process_map_says_which_stage_is_allocated(client, engine):
    dp = imported(client, engine)
    stages = {
        s["name"]: s
        for s in client.get(f"/api/v1/datapoints/{dp}/process-map").json()["stages"]
    }
    assert stages[ORG]["allocation_share"] == pytest.approx(0.025)
    assert stages[CONTRACT]["allocation_share"] is None  # 不分摊 = 不写


def test_the_95_percent_range_reads_as_a_range_with_matching_decimals():
    from app.export import format_range

    assert format_range(0.9345, 1.4) == "0.93 to 1.40"  # 不像减号，两头同样的小数位
    assert format_range(34.6, 47.9) == "34.6 to 47.9"
    assert format_range(780.2, 1290.6) == "780 to 1,291"
    assert format_range(0.0, 0.0) == "0 to 0"
