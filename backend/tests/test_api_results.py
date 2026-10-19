"""测试 LCIA 计算和结果接口（M4，#11）。

验收清单 ⑤“在一个测试文件上与手算结果一致到 0.1%”：下面的小数据集是虚构的，
每条 flow 的手算过程写在注释里，测试比较系统算出的结果和手算结果。
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import Base, get_session, make_engine
from app.main import app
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
    Process,
    Project,
    SourceFile,
    SourceKind,
    UnitConversion,
)

REFERENCE = 1000  # 参考流：1,000 m2*man-day

# 手算（影响 = 数量 × 单位换算 × 因子值）：
#   Electricity    1200 kWh × 1 × 0.4168           GWP 500.16    CED 1200 × 9.8  = 11760
#   Diesel         50 l × 38.6 MJ/l = 1930 MJ × 0.0741 GWP 143.013 CED 1930 × 1.2 = 2316
#   Paper          2000 g → 2 kg × 1.3             GWP 2.6       CED 2 × 25      = 50
#   Water          30 m3 × 1.297                   GWP 38.91     CED 没有值（SEFR 只有 GWP）
#   Cooling        36 MJ → 10 kWh × 0.4168         GWP 4.168     CED 10 × 9.8    = 98
#   其余 4 条算不出：未审核、没有合适因子、缺单位换算、没匹配
HAND_GWP = 500.16 + 143.013 + 2.6 + 38.91 + 4.168  # = 688.851
HAND_CED = 11760 + 2316 + 50 + 98  # = 14224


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


def build(engine, reference=REFERENCE, conversion_in_file=REFERENCE) -> int:
    """建好上面那个虚构的 datapoint，返回它的 id。"""
    with Session(engine) as s:
        gwp = ImpactCategory(
            code="gwp100", method="IPCC 2021", name="GWP100", unit="kg CO2-eq"
        )
        ced = ImpactCategory(code="ced_total", method="CED", name="total", unit="MJ-eq")
        dp = Datapoint(
            project=Project(name="P"),
            name="D1",
            functional_unit="1 m2 secured for one man-day",
            reference_amount=reference,
            reference_unit="m2*man-day",
        )
        dp.stages = [
            LifeCycleStage(name="Preparation", seq=1),
            LifeCycleStage(name="Operations", seq=2),
        ]
        dp.impact_categories = [gwp, ced]
        s.add(dp)
        s.flush()
        prep, ops = dp.stages
        p_prep = Process(datapoint_id=dp.id, stage_id=prep.id, name="Prep", seq=1)
        p_ops = Process(datapoint_id=dp.id, stage_id=ops.id, name="Ops", seq=2)
        source = FactorSource(name="Test", version="1")
        sf = SourceFile(
            datapoint_id=dp.id,
            filename="matrix.xlsx",
            kind=SourceKind.MATRIX,
            profile={
                "reference_flow": {
                    "name": "Security service",
                    "unit": "unit",
                    "conversion_factor": conversion_in_file,
                }
            },
        )
        s.add_all([p_prep, p_ops, source, sf])
        s.flush()

        def factor(code, name, unit, **values):
            f = EmissionFactor(code=code, source=source, name=name, unit=unit)
            s.add(f)
            s.flush()
            for cat, v in ((gwp, values.get("gwp")), (ced, values.get("ced"))):
                if v is not None:
                    s.add(
                        FactorImpact(factor_id=f.id, impact_category_id=cat.id, value=v)
                    )
            return f

        grid = factor("F1", "Grid electricity", "kWh", gwp=0.4168, ced=9.8)
        diesel = factor("F2", "Diesel, burned", "MJ", gwp=0.0741, ced=1.2)
        paper = factor("F3", "Paper", "kg", gwp=1.3, ced=25.0)
        water = factor("F4", "Water (SEFR)", "m3", gwp=1.297)

        row = 0

        def activity(
            name, qty, unit, std_qty, std_unit, stage=ops, process=p_ops, category=None
        ):
            nonlocal row
            row += 1
            a = Activity(
                datapoint_id=dp.id,
                source_file_id=sf.id,
                source_row=row,
                raw_name=name,
                name_scrubbed=name,
                quantity=qty,
                unit=unit,
                std_quantity=std_qty,
                std_unit=std_unit,
                stage_id=stage.id if stage else None,
                process_id=process.id if process else None,
                flow_type="input",
                category=category,
            )
            s.add(a)
            s.flush()
            return a

        def mapping(a, f, status=MappingStatus.APPROVED, conversion=None):
            s.add(
                EfMapping(
                    activity_id=a.id,
                    chosen_factor_id=f.id if f else None,
                    status=status,
                    no_suitable_factor=f is None,
                    unit_conversion_id=conversion.id if conversion else None,
                )
            )

        # 类别（Tier 2）给 #19 热点测试用；Laptop 等算不出的不需要
        svc_elec, office_elec = "Electricity (Service related)", "Electricity (Office)"
        mapping(
            activity("Electricity", 1200, "kWh", 1200, "kWh", category=svc_elec), grid
        )
        litre_to_mj = UnitConversion(
            from_unit="l", to_unit="MJ", factor=38.6, source_or_assumption="Diesel LHV"
        )
        s.add(litre_to_mj)
        s.flush()
        diesel_flow = activity(
            "Diesel", 50, "l", 50, "l", category="Transport (Service related)"
        )
        mapping(diesel_flow, diesel, conversion=litre_to_mj)
        paper_flow = activity(
            "Paper",
            2000,
            "g",
            2,
            "kg",
            prep,
            p_prep,
            "Materials and equipment (Office)",
        )
        mapping(paper_flow, paper)
        water_flow = activity(
            "Water", 30, "m3", 30, "m3", category="Materials and equipment (Office)"
        )
        mapping(water_flow, water)
        cooling = activity("Cooling", 36, "MJ", 36, "MJ", category=office_elec)
        mapping(cooling, grid)  # 按单位定义自动换算
        mapping(
            activity("Laptop", 3, "unit", 3, "unit"), paper, MappingStatus.SUGGESTED
        )
        mapping(activity("Waste", 5, "kg", 5, "kg"), None, MappingStatus.REJECTED)
        mapping(activity("Fuel", 10, "l", 10, "l"), diesel)  # 研究员还没填换算
        activity("Unknown", 1, "kg", 1, "kg", stage=None, process=None)  # 没匹配
        s.commit()
        return dp.id


def results(client, dp):
    r = client.get(f"/api/v1/datapoints/{dp}/results")
    assert r.status_code == 200, r.text
    return r.json()


def test_totals_match_the_hand_calculation_to_0_1_percent(client, engine):
    body = results(client, build(engine))
    cats = {c["code"]: c for c in body["categories"]}
    assert cats["gwp100"]["total"] == pytest.approx(HAND_GWP, rel=1e-3)
    assert cats["gwp100"]["per_fu"] == pytest.approx(HAND_GWP / REFERENCE, rel=1e-3)
    assert cats["ced_total"]["total"] == pytest.approx(HAND_CED, rel=1e-3)
    assert cats["ced_total"]["per_fu"] == pytest.approx(HAND_CED / REFERENCE, rel=1e-3)
    # 实际上和手算完全一致（只有浮点误差）
    assert cats["gwp100"]["total"] == pytest.approx(688.851, rel=1e-9)
    assert body["reference_amount"] == REFERENCE
    assert body["warnings"] == []


def test_each_flow_shows_its_conversion_and_impact_per_functional_unit(client, engine):
    body = results(client, build(engine))
    flows = {
        f["name"]: f
        for st in body["stages"]
        for p in st["processes"]
        for f in p["flows"]
    }
    diesel = flows["Diesel"]
    assert diesel["conversion_factor"] == 38.6
    assert diesel["converted_quantity"] == pytest.approx(1930)
    assert diesel["impacts"]["gwp100"] == pytest.approx(143.013 / REFERENCE)
    cooling = flows["Cooling"]  # 36 MJ → 10 kWh
    assert cooling["conversion_factor"] == pytest.approx(1 / 3.6)
    assert cooling["converted_quantity"] == pytest.approx(10)
    assert flows["Paper"]["quantity"] == 2 and flows["Paper"]["unit"] == "kg"


def test_missing_values_are_never_counted_as_zero_silently(client, engine):
    body = results(client, build(engine))
    cats = {c["code"]: c for c in body["categories"]}
    gwp, ced = cats["gwp100"]["coverage"], cats["ced_total"]["coverage"]
    assert (gwp["flows"], gwp["with_value"]) == (9, 5)
    assert gwp["share"] == pytest.approx(5 / 9)
    assert gwp["missing"] == {
        "not_reviewed": 1,
        "no_suitable_factor": 1,
        "unit_mismatch": 1,
        "not_matched": 1,
    }
    # SEFR 水的因子只有 GWP：CED 少一条，原因是 no_value
    assert ced["with_value"] == 4 and ced["missing"]["no_value"] == 1

    flows = {
        f["name"]: f
        for st in body["stages"]
        for p in st["processes"]
        for f in p["flows"]
    }
    assert flows["Water"]["impacts"]["ced_total"] is None
    assert flows["Water"]["missing"] == {"ced_total": "no_value"}
    assert flows["Laptop"]["impacts"] == {"gwp100": None, "ced_total": None}
    assert flows["Fuel"]["missing"]["gwp100"] == "unit_mismatch"


def test_inventory_is_grouped_by_stage_and_process_with_subtotals(client, engine):
    body = results(client, build(engine))
    assert [s["name"] for s in body["stages"]] == [
        "Preparation",
        "Operations",
        "No stage",
    ]
    prep, ops, none = body["stages"]
    assert prep["totals"]["gwp100"] == pytest.approx(2.6 / REFERENCE)
    assert [p["name"] for p in ops["processes"]] == ["Ops"]
    assert ops["totals"]["gwp100"] == pytest.approx((HAND_GWP - 2.6) / REFERENCE)
    assert none["processes"][0]["name"] == "No process"
    assert none["totals"]["gwp100"] == 0  # 只有一条没匹配的
    # 各阶段小计加起来 = 总量
    total = next(c for c in body["categories"] if c["code"] == "gwp100")["per_fu"]
    assert sum(s["totals"]["gwp100"] for s in body["stages"]) == pytest.approx(total)


def test_a_different_conversion_in_the_file_gives_a_warning(client, engine):
    body = results(client, build(engine, reference=1000, conversion_in_file=2500))
    assert len(body["warnings"]) == 1 and "2500" in body["warnings"][0]


def test_incomplete_goal_scope_is_409_and_unknown_datapoint_404(client, engine):
    with Session(engine) as s:
        dp = Datapoint(project=Project(name="P"), name="empty")
        s.add(dp)
        s.commit()
        dp_id = dp.id
    r = client.get(f"/api/v1/datapoints/{dp_id}/results")
    assert r.status_code == 409 and r.json()["code"] == "goal_scope_incomplete"
    assert client.get("/api/v1/datapoints/999/results").status_code == 404
