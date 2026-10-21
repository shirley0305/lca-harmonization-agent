"""测试敏感性分析（S5，FR-31）：把 flow 的因子换成 Agent 的其他建议，总量变多少。

用 test_api_results.py 的虚构数据集（参考流 1000；每功能单位 GWP 0.688851、CED 14.224），
再给三条 flow 加上 Agent 的 Top-3。手算：
  Electricity 1200 kWh，现在 Grid 0.4168（GWP 0.50016 / FU，CED 11.76 / FU）
    第 2 名 0.5 kg/kWh、CED 10：flow 0.6 → GWP 总量 0.788691（+14.49%）；CED 12 → 14.464
    第 3 名 0.1 kg/MJ（按定义 1 kWh = 3.6 MJ）：flow 0.432 → 0.620691（−9.89%）；CED 没有值
  Diesel 50 l（研究员填的换算 38.6 MJ/l = 1930 MJ），第 2 名 0.08 kg/MJ、CED 1.5：GWP flow 0.1544 → +1.65%；
    CED flow 2.895（原 2.316）→ +4.07%
  Paper 2 kg，第 2 名的单位是 unit（kg 换不过去）→ 算不出（unit_mismatch），不进列表
"""

# ruff: noqa: F811
# ↑ 测试环境 client / engine 写在 test_api_results.py，导入后 pytest 按参数名交给下面的测试

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_api_results import REFERENCE, build, client, engine  # noqa: F401

from app.models import (
    Activity,
    AgentRun,
    EfMapping,
    EmissionFactor,
    FactorImpact,
    FactorSource,
    ImpactCategory,
    MappingSuggestion,
)

GWP_TOTAL = 688.851 / REFERENCE
CED_TOTAL = 14224 / REFERENCE


def add_suggestions(engine, dp: int) -> dict[str, int]:
    """给 Electricity、Diesel、Paper 加 Top-3（第 1 名 = 现在选的因子）。返回活动名 → id。"""
    with Session(engine) as s:
        source = FactorSource(name="Alt", version="1")
        gwp = s.scalar(select(ImpactCategory).where(ImpactCategory.code == "gwp100"))
        ced = s.scalar(select(ImpactCategory).where(ImpactCategory.code == "ced_total"))

        def factor(code, unit, g, c=None):
            f = EmissionFactor(code=code, source=source, name=f"Alt {code}", unit=unit)
            s.add(f)
            s.flush()
            s.add(FactorImpact(factor_id=f.id, impact_category_id=gwp.id, value=g))
            if c is not None:
                s.add(FactorImpact(factor_id=f.id, impact_category_id=ced.id, value=c))
            return f

        run = AgentRun(datapoint_id=dp, kind="match")
        s.add(run)
        s.flush()
        alternatives = {
            "Electricity": [factor("A1", "kWh", 0.5, 10.0), factor("A2", "MJ", 0.1)],
            "Diesel": [factor("A3", "MJ", 0.08, 1.5)],
            "Paper": [factor("A4", "unit", 5.0, 50.0)],
        }
        ids = {}
        for name, alts in alternatives.items():
            a = s.scalar(select(Activity).where(Activity.raw_name == name))
            m = s.scalar(select(EfMapping).where(EfMapping.activity_id == a.id))
            for rank, fid in enumerate([m.chosen_factor_id, *[f.id for f in alts]], 1):
                s.add(
                    MappingSuggestion(
                        mapping_id=m.id,
                        factor_id=fid,
                        agent_run_id=run.id,
                        rank=rank,
                        reason="test",
                        confidence=1 - rank / 10,
                    )
                )
            ids[name] = a.id
        for name in ("Laptop", "Unknown", "Water"):
            ids[name] = s.scalar(select(Activity.id).where(Activity.raw_name == name))
        s.commit()
        return ids


def get(client, url):
    r = client.get(url)
    assert r.status_code == 200, r.text
    return r.json()


def test_alternatives_change_the_total_as_calculated_by_hand(client, engine):
    dp = build(engine)
    ids = add_suggestions(engine, dp)
    body = get(client, f"/api/v1/datapoints/{dp}/sensitivity/{ids['Electricity']}")
    cats = {c["code"]: c for c in body["categories"]}
    assert cats["gwp100"]["total"] == pytest.approx(GWP_TOTAL)
    assert body["counted"] is True and body["stage"] == "Operations"
    current, second, third = body["options"]
    assert current["current"] and current["rank"] == 1
    assert current["results"]["gwp100"]["change"] == pytest.approx(0)
    assert second["rank"] == 2 and second["confidence"] == pytest.approx(0.8)
    g = second["results"]["gwp100"]
    assert g["flow_value"] == pytest.approx(0.6)
    assert g["total"] == pytest.approx(0.788691)
    assert g["change"] == pytest.approx(0.09984 / 0.688851)
    # 每个指标都显示（FR-31 验收）
    assert second["results"]["ced_total"]["total"] == pytest.approx(14.464)
    assert second["results"]["ced_total"]["change"] == pytest.approx(0.24 / 14.224)
    # 第 3 名按单位定义换算 kWh → MJ；CED 没有值不当 0
    assert third["conversion"] == pytest.approx(3.6)
    assert third["results"]["gwp100"]["total"] == pytest.approx(0.620691)
    assert third["results"]["ced_total"] == {
        "flow_value": None,
        "total": None,
        "change": None,
        "missing": "no_value",
    }


def test_the_researcher_entered_conversion_is_reused_for_alternatives(client, engine):
    dp = build(engine)
    ids = add_suggestions(engine, dp)
    body = get(client, f"/api/v1/datapoints/{dp}/sensitivity/{ids['Diesel']}")
    alt = body["options"][1]
    assert alt["conversion"] == pytest.approx(38.6)
    assert alt["results"]["gwp100"]["flow_value"] == pytest.approx(0.1544)


def test_unit_mismatch_is_reported_not_guessed(client, engine):
    dp = build(engine)
    ids = add_suggestions(engine, dp)
    body = get(client, f"/api/v1/datapoints/{dp}/sensitivity/{ids['Paper']}")
    alt = body["options"][1]
    assert alt["factor"]["unit"] == "unit" and alt["conversion"] is None
    assert alt["results"]["gwp100"]["missing"] == "unit_mismatch"
    assert body["swing"]["gwp100"] == 0


def test_list_ranks_counted_flows_by_largest_change(client, engine):
    dp = build(engine)
    add_suggestions(engine, dp)
    body = get(client, f"/api/v1/datapoints/{dp}/sensitivity")
    assert body["category"] == "gwp100"
    names = [f["name"] for f in body["flows"]]
    # Paper 的其他候选算不出、Water 没有其他候选、Laptop 还没算进结果 → 都不列
    assert names == ["Electricity", "Diesel"]
    assert body["flows"][0]["swing"]["gwp100"] == pytest.approx(0.09984 / 0.688851)
    assert body["flows"][1]["swing"]["gwp100"] == pytest.approx(0.011387 / 0.688851)
    ced = get(client, f"/api/v1/datapoints/{dp}/sensitivity?category=ced_total&top=1")
    # CED 下排序不同：Diesel 1930 MJ × (1.5 − 1.2) = +0.579 / FU（+4.1%）> Electricity +0.24（+1.7%）
    assert [f["name"] for f in ced["flows"]] == ["Diesel"]
    assert ced["flows"][0]["swing"]["ced_total"] == pytest.approx(0.579 / 14.224)


def test_a_flow_not_yet_counted_shows_what_each_option_would_add(client, engine):
    dp = build(engine)
    ids = add_suggestions(engine, dp)
    body = get(client, f"/api/v1/datapoints/{dp}/sensitivity/{ids['Laptop']}")
    assert body["counted"] is False
    # Laptop 现在选的是 Paper 因子（kg），活动单位是 unit → 换不过去
    assert body["options"][0]["results"]["gwp100"]["missing"] == "unit_mismatch"


def test_errors(client, engine):
    dp = build(engine)
    ids = add_suggestions(engine, dp)
    base = f"/api/v1/datapoints/{dp}/sensitivity"
    r = client.get(f"{base}/{ids['Unknown']}")  # 没匹配
    assert r.status_code == 409 and r.json()["code"] == "no_factor_options"
    r = client.get(f"{base}/999999")
    assert r.status_code == 404 and r.json()["code"] == "activity_not_found"
    r = client.get(f"{base}?category=water")
    assert r.status_code == 422 and r.json()["code"] == "unknown_impact_category"
    r = client.get("/api/v1/datapoints/999/sensitivity")
    assert r.status_code == 404
