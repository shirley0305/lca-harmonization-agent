"""测试数据质量评分（S1，FR-17）：规则建议、研究员修改、整份研究的加权分。数字是虚构的。

手算（研究 = Singapore, 2024；参考流 10；影响 = 数量 × 因子值）：
  Electricity  100 kWh × 0.5（SEFR, SG, 2023）     = 50   技术 2  时间 1  地域 1  可靠 2
  Laptop       1 unit × 200（ecoinvent 3.11, GLO） = 200  技术 3  时间 1  地域 4  可靠 2
  Commute      1000 person*km × 0.05（ecoinvent RoW）= 50  技术 3  时间 1  地域 3  可靠 4
  Stationery   500 SGD × 0.2（文献, SG, 没有年份）  = 100  技术 4  时间 1  地域 1  可靠 2
  Paper        没匹配因子 → 看因子的 3 个维度没有分，也不参与加权
  完整性全部 2
加权（权重 50 / 200 / 50 / 100，共 400）：技术 1250/400 = 3.125；时间 1；地域 1100/400 = 2.75；
完整性 2；可靠性 900/400 = 2.25
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import Base, get_session, make_engine
from app.dqr import suggest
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
    Project,
    SourceFile,
    SourceKind,
)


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


def build(engine, geography="Singapore", time_period="2024", reference=10.0) -> int:
    with Session(engine) as s:
        gwp = ImpactCategory(
            code="gwp100", method="IPCC 2021", name="GWP100", unit="kg CO2-eq"
        )
        dp = Datapoint(
            project=Project(name="P"),
            name="D",
            functional_unit="1 man-day",
            reference_amount=reference,
            reference_unit="man-day",
            geography=geography,
            time_period=time_period,
        )
        dp.stages = [LifeCycleStage(name="Operations", seq=1)]
        dp.impact_categories = [gwp]
        s.add(dp)
        s.flush()
        sf = SourceFile(datapoint_id=dp.id, filename="m.xlsx", kind=SourceKind.MATRIX)
        sefr = FactorSource(name="SEFR", version="public export")
        eco = FactorSource(name="ecoinvent", version="3.11 cut-off")
        lit = FactorSource(name="Literature / expert-derived", version="EF sheet")
        s.add(sf)
        s.flush()

        def factor(code, name, unit, geo, source, value, year=None):
            f = EmissionFactor(
                code=code, source=source, name=name, unit=unit, geography=geo, year=year
            )
            s.add(f)
            s.flush()
            s.add(FactorImpact(factor_id=f.id, impact_category_id=gwp.id, value=value))
            return f

        def activity(name, qty, unit, f, category=None):
            a = Activity(
                datapoint_id=dp.id,
                source_file_id=sf.id,
                raw_name=name,
                name_scrubbed=name,
                quantity=qty,
                unit=unit,
                std_quantity=qty,
                std_unit=unit,
                stage_id=dp.stages[0].id,
                category=category,
            )
            s.add(a)
            s.flush()
            if f is not None:
                s.add(
                    EfMapping(
                        activity_id=a.id,
                        chosen_factor_id=f.id,
                        status=MappingStatus.APPROVED,
                    )
                )

        activity(
            "Electricity",
            100,
            "kWh",
            factor("F1", "Grid", "kWh", "SG", sefr, 0.5, 2023),
        )
        activity("Laptop", 1, "unit", factor("F2", "laptop", "unit", "GLO", eco, 200))
        activity(
            "Commute",
            1000,
            "person*km",
            factor("F3", "coach", "person*km", "RoW", eco, 0.05),
            "Transport (Employee Commute)",
        )
        activity(
            "Stationery", 500, "SGD", factor("F4", "Stationery", "SGD", "SG", lit, 0.2)
        )
        activity("Paper", 3, "kg", None)
        s.commit()
        return dp.id


def get(client, dp, **params):
    r = client.get(f"/api/v1/datapoints/{dp}/data-quality", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def scores(data) -> dict[str, list]:
    dims = data["dimensions"]
    return {
        a["name"]: [a["ratings"][d]["score"] for d in dims] for a in data["activities"]
    }


# ---- 规则建议 ----


def test_each_activity_gets_a_rule_based_rating_and_reason(client, engine):
    data = get(client, build(engine))
    assert data["dimensions"] == [
        "technological",
        "temporal",
        "geographical",
        "completeness",
        "reliability",
    ]
    assert scores(data) == {
        "Electricity": [2, 1, 1, 2, 2],
        "Laptop": [3, 1, 4, 2, 2],
        "Commute": [3, 1, 3, 2, 4],
        "Stationery": [4, 1, 1, 2, 2],
        "Paper": [None, None, None, 2, 2],  # 还没选因子
    }
    for a in data["activities"]:
        for r in a["ratings"].values():
            assert r["by"] == "rule" and len(r["reason"]) > 10  # 每个分都有理由
    laptop = next(a for a in data["activities"] if a["name"] == "Laptop")
    assert "global average" in laptop["ratings"]["geographical"]["reason"]
    assert laptop["factor"] == "laptop" and laptop["factor_geography"] == "GLO"
    assert laptop["impact"] == pytest.approx(200 / 10)  # 每功能单位
    assert laptop["share"] == pytest.approx(200 / 400)
    paper = next(a for a in data["activities"] if a["name"] == "Paper")
    assert paper["impact"] is None and paper["share"] is None
    assert laptop["ratings"]["geographical"]["suggested_score"] == 4


def test_the_study_rating_is_weighted_by_contribution(client, engine):
    s = get(client, build(engine))["summary"]
    assert s["category"] == "gwp100"
    got = {d: v["score"] for d, v in s["dimensions"].items()}
    assert got == pytest.approx(
        {
            "technological": 3.125,
            "temporal": 1.0,
            "geographical": 2.75,
            "completeness": 2.0,
            "reliability": 2.25,
        }
    )
    assert s["dimensions"]["completeness"]["flows"] == 4  # Paper 没算进结果，不参与


def test_missing_geography_and_period_use_stated_defaults(client, engine):
    data = get(client, build(engine, geography=None, time_period=None))
    elec = next(a for a in data["activities"] if a["name"] == "Electricity")
    assert elec["ratings"]["geographical"]["score"] == 1
    assert "assumed Singapore" in elec["ratings"]["geographical"]["reason"]
    assert "assumed last year" in elec["ratings"]["temporal"]["reason"]


def test_without_a_complete_goal_and_scope_there_is_no_summary(client, engine):
    data = get(client, build(engine, reference=None))
    assert data["summary"] is None and "goal and scope" in data["note"]
    assert len(data["activities"]) == 5  # 逐条的分照样有


def test_more_rules():
    """其他国家、不知道地区、年份太旧、问卷导入、按距离计的运输。"""
    dp = Datapoint(name="D", geography="SG", time_period="2020–2025")
    src = FactorSource(name="SEFR", version="x")

    def f(geo, year=None, unit="kg"):
        return EmissionFactor(
            code="X", name="x", unit=unit, geography=geo, year=year, source=src
        )

    a = Activity(raw_name="Mop", name_scrubbed="Mop", unit="kg", std_unit="kg")
    assert suggest(a, f("CH"), dp, None)["geographical"].score == 3
    assert (
        suggest(a, f("Europe without Switzerland"), dp, None)["geographical"].score == 3
    )
    assert suggest(a, f(None), dp, None)["geographical"].score == 5
    assert suggest(a, f("SG", 2018), dp, None)["temporal"].score == 5  # 2025 − 2018
    assert suggest(a, f("SG", 2023), dp, None)["temporal"].score == 2
    assert suggest(a, f("SG"), dp, SourceKind.QUESTIONNAIRE)["reliability"].score == 3
    van = Activity(
        raw_name="Van",
        name_scrubbed="Van",
        unit="metric ton*km",
        std_unit="metric ton*km",
    )
    assert suggest(van, f("SG"), dp, None)["reliability"].score == 4


# ---- 研究员修改 ----


def put(client, activity_id, body):
    return client.put(f"/api/v1/activities/{activity_id}/data-quality", json=body)


def test_a_researcher_can_override_and_undo_a_rating(client, engine):
    dp = build(engine)
    laptop = next(a for a in get(client, dp)["activities"] if a["name"] == "Laptop")
    r = put(
        client,
        laptop["activity_id"],
        {"temporal": {"score": 3, "reason": "Bought in 2021"}},
    )
    assert r.status_code == 200, r.text
    assert r.json()["ratings"]["temporal"] == {
        "score": 3,
        "reason": "Bought in 2021",
        "by": "researcher",
        "suggested_score": 1,  # 页面据此显示规则原本的建议
        "suggested_reason": "Factor year 2024, study year 2024: 0 year(s) apart.",
    }
    # 时间维度加权：(50×1 + 200×3 + 50×1 + 100×1) ÷ 400 = 2.0
    s = get(client, dp)["summary"]
    assert s["dimensions"]["temporal"]["score"] == pytest.approx(2.0)

    log = client.get(f"/api/v1/datapoints/{dp}/audit-log").json()
    assert log[-1]["action"] == "data_quality" and log[-1]["activity"] == "Laptop"
    assert log[-1]["after"] == {"temporal": {"score": 3, "reason": "Bought in 2021"}}

    r = put(client, laptop["activity_id"], {"temporal": None})  # 撤销 → 回到规则建议
    assert r.json()["ratings"]["temporal"]["by"] == "rule"
    assert r.json()["ratings"]["temporal"]["score"] == 1


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"accuracy": {"score": 2, "reason": "Not a DQR dimension"}},
        {"temporal": {"score": 6, "reason": "Out of range"}},
        {"temporal": {"score": 2, "reason": ""}},  # 改分要写理由
    ],
)
def test_bad_overrides_are_rejected(client, engine, body):
    dp = build(engine)
    aid = get(client, dp)["activities"][0]["activity_id"]
    assert put(client, aid, body).status_code == 422


def test_unknown_datapoint_and_activity_are_404(client):
    assert client.get("/api/v1/datapoints/99/data-quality").status_code == 404
    body = {"temporal": {"score": 2, "reason": "Some reason"}}
    assert put(client, 99, body).status_code == 404


def test_export_carries_the_ratings(client, engine):
    dp = build(engine)
    r = client.get(f"/api/v1/datapoints/{dp}/export?format=json&allow_open=true")
    data = r.json()
    laptop = next(a for a in data["activities"] if a["flow"] == "Laptop")
    assert laptop["dqr_geographical"] == 4
    assert laptop["data_quality"]["geographical"]["by"] == "rule"
    assert data["summary"]["data_quality"]["scores"]["technological"] == pytest.approx(
        3.125
    )
    xlsx = client.get(f"/api/v1/datapoints/{dp}/export?format=xlsx&allow_open=true")
    assert xlsx.status_code == 200
