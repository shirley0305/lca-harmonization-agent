"""测试不确定性分析（FR-34）：pedigree 换算、Monte Carlo 的范围、每条 flow 的贡献。数字是虚构的。

研究同 test_data_quality.build()：每功能单位 Electricity 5、Laptop 20、Commute 5、Stationery 10，共 40；
Paper 没有因子、不算进结果。

手算 σ²（ln 空间，= (ln U)² / 4；basic U = 1.05 → 0.000595）：
  Stationery 分 [4,1,1,2,2]：技术 U 1.5 → 0.04110；完整性、可靠性 2 → 0.000098 + 0.000595；
             合计 0.04239 → 方差 ≈ 10² × σ² ≈ 4.3（对数正态的精确公式略大一点）
  Laptop     分 [3,1,4,2,2]：0.00831 + 0.000098 + 0.000098 + 0.000595 + 0.000595 = 0.00970 → 20² × σ² ≈ 3.9
  → Stationery 只占结果的 25%，但对范围宽度的贡献最大（数据质量差：按金额的因子）
"""

import math

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import Base, get_session, make_engine
from app.main import app
from app.uncertainty import flow_sigma2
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


def get(client, dp, **params):
    r = client.get(f"/api/v1/datapoints/{dp}/uncertainty", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_pedigree_scores_turn_into_a_variance():
    best = {
        d: 1
        for d in (
            "technological",
            "temporal",
            "geographical",
            "completeness",
            "reliability",
        )
    }
    s2, defaulted = flow_sigma2(best)
    assert s2 == pytest.approx(math.log(1.05) ** 2 / 4)  # 只剩 basic uncertainty
    assert defaulted == 0

    stationery = dict(best, technological=4, completeness=2, reliability=2)
    assert flow_sigma2(stationery)[0] == pytest.approx(0.04239, abs=2e-5)

    # 没有分的维度按 3 分算，并报告个数
    s2, defaulted = flow_sigma2(dict(best, technological=None))
    assert s2 == pytest.approx(flow_sigma2(dict(best, technological=3))[0])
    assert defaulted == 1


def test_range_around_the_calculated_total(client, engine):
    data = get(client, build(engine))
    assert data["category"] == "gwp100"
    assert data["total"] == pytest.approx(40)
    assert data["runs"] == 10_000
    assert data["low"] < data["total"] < data["high"]
    # 中位数接近算出来的总量（各 flow 的中位数 = 它的值）
    assert data["median"] == pytest.approx(40, rel=0.02)
    # 只有 4 条 flow、数据质量还行：范围大约 ±10–20%
    assert 0.75 * 40 < data["low"] < 0.95 * 40
    assert 1.05 * 40 < data["high"] < 1.3 * 40
    # 直方图覆盖 0.5%–99.5%：大约 99% 的轮数在里面
    assert sum(b["runs"] for b in data["histogram"]) == pytest.approx(9_900, abs=60)


def test_same_answer_every_time(client, engine):
    dp = build(engine)
    assert get(client, dp) == get(client, dp)


def test_flows_ranked_by_their_share_of_the_spread(client, engine):
    data = get(client, build(engine))
    names = [f["name"] for f in data["flows"]]
    assert names[0] == "Stationery"  # 占 25%，但按金额的因子（技术 4 分）
    assert names[1] == "Laptop"
    assert "Paper" not in names  # 没算进结果
    assert sum(f["spread_share"] for f in data["flows"]) == pytest.approx(1)
    stationery = data["flows"][0]
    assert stationery["share"] == pytest.approx(0.25)
    assert stationery["scores"] == {
        "technological": 4,
        "temporal": 1,
        "geographical": 1,
        "completeness": 2,
        "reliability": 2,
    }
    assert data["flows_defaulted"] == 0


def test_better_data_narrows_the_range(client, engine):
    dp = build(engine)
    before = get(client, dp)
    stationery = before["flows"][0]["activity_id"]
    r = client.put(
        f"/api/v1/activities/{stationery}/data-quality",
        json={
            "technological": {"score": 1, "reason": "Measured from supplier invoices"}
        },
    )
    assert r.status_code == 200, r.text
    after = get(client, dp)
    assert after["high"] - after["low"] < before["high"] - before["low"]
    assert after["flows"][0]["name"] == "Laptop"


def test_needs_goal_and_scope(client, engine):
    dp = build(engine, reference=None)
    r = client.get(f"/api/v1/datapoints/{dp}/uncertainty")
    assert r.status_code == 409
    assert r.json()["code"] == "goal_scope_incomplete"


def test_unknown_category_or_study(client, engine):
    dp = build(engine)
    r = client.get(f"/api/v1/datapoints/{dp}/uncertainty", params={"category": "x"})
    assert r.status_code == 422
    assert client.get("/api/v1/datapoints/999/uncertainty").status_code == 404
