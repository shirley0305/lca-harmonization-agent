"""测试减排情景（11 的 ⑦）：措施按顺序叠加、只动算进结果的 flow、换因子算不出时跳过并说明。

用 test_api_results.py 的虚构数据集（参考流 1000）。算进结果的 flow（每功能单位）：
  GWP：Electricity 0.50016（Electricity (Service related)）、Diesel 0.143013、Paper 0.0026、
       Water 0.03891、Cooling 0.004168（Electricity (Office)）→ 合计 0.688851
  CED：Electricity 11.76、Diesel 2.316、Paper 0.05、Cooling 0.098（Water 没有 CED）→ 合计 14.224
手算：
  ① Electricity（Tier 1）少用 20%：GWP −0.2 × (0.50016 + 0.004168) = −0.1008656；CED −0.2 × 11.858 = −2.3716
  ② Electricity (Service related) 50% 换成 Solar（0.05 kg/kWh，没有 CED）：
     单独做：1200 × 0.05 / 1000 = 0.06 → flow 0.5 × 0.50016 + 0.5 × 0.06 = 0.28008 → −0.22008；CED 跳过 1 条（no_value）
     接在 ① 后面：0.8 × (0.5 × 0.50016 + 0.5 × 0.06) − 0.8 × 0.50016 = −0.176064
"""

# ruff: noqa: F811

import pytest
from conftest import TEST_USER
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from test_api_results import REFERENCE, build, client, engine  # noqa: F401

from app.auth import current_user
from app.main import app
from app.models import (
    Activity,
    AuditLog,
    Datapoint,
    EmissionFactor,
    FactorImpact,
    FactorSource,
    ImpactCategory,
    Scenario,
    UserRole,
)
from app.study_delete import delete_datapoint, delete_mappings

GWP = 688.851 / REFERENCE
CED = 14224 / REFERENCE


def add_factor(engine, name, unit, gwp=None) -> int:
    with Session(engine) as s:
        f = EmissionFactor(
            code=name[:8],
            source=FactorSource(name=f"S-{name}", version="1"),
            name=name,
            unit=unit,
        )
        s.add(f)
        s.flush()
        if gwp is not None:
            cat = s.scalar(
                select(ImpactCategory).where(ImpactCategory.code == "gwp100")
            )
            s.add(FactorImpact(factor_id=f.id, impact_category_id=cat.id, value=gwp))
        s.commit()
        return f.id


def activity_id(engine, name) -> int:
    with Session(engine) as s:
        return s.scalar(select(Activity.id).where(Activity.raw_name == name))


def reduce(category, percent):
    return {
        "target": {"kind": "category", "category": category},
        "change": {"kind": "reduce", "percent": percent},
    }


def switch(target, factor_id, percent=100):
    return {
        "target": target,
        "change": {"kind": "switch", "percent": percent, "factor_id": factor_id},
    }


def preview(client, dp, *measures):
    r = client.post(
        f"/api/v1/datapoints/{dp}/scenarios/preview", json={"measures": list(measures)}
    )
    assert r.status_code == 200, r.text
    return {c["code"]: c for c in r.json()["results"]}


def test_reduce_a_tier1_category(client, engine):
    dp = build(engine)
    res = preview(client, dp, reduce("Electricity", 20))
    gwp, ced = res["gwp100"], res["ced_total"]
    assert gwp["baseline"] == pytest.approx(GWP)
    assert gwp["measures"][0]["flows"] == 2
    assert gwp["measures"][0]["delta"] == pytest.approx(-0.1008656)
    assert gwp["scenario"] == pytest.approx(GWP - 0.1008656)
    assert gwp["share"] == pytest.approx(-0.1008656 / GWP)
    assert ced["measures"][0]["delta"] == pytest.approx(-2.3716)
    assert ced["baseline"] == pytest.approx(CED)


def test_full_category_name_matches_only_that_category(client, engine):
    dp = build(engine)
    res = preview(client, dp, reduce("Electricity (Office)", 50))
    assert res["gwp100"]["measures"][0]["flows"] == 1
    assert res["gwp100"]["change"] == pytest.approx(-0.5 * 0.004168)


def test_switch_part_to_another_factor_and_skip_missing_values(client, engine):
    dp = build(engine)
    solar = add_factor(engine, "Solar", "kWh", gwp=0.05)
    target = {"kind": "category", "category": "Electricity (Service related)"}
    res = preview(client, dp, switch(target, solar, 50))
    assert res["gwp100"]["change"] == pytest.approx(-0.22008)
    assert res["gwp100"]["measures"][0]["skipped"] == {}
    # Solar 没有 CED：这条 flow 在 CED 下不变，并说明原因
    assert res["ced_total"]["change"] == pytest.approx(0)
    assert res["ced_total"]["measures"][0]["skipped"] == {"no_value": 1}


def test_measures_apply_in_order(client, engine):
    dp = build(engine)
    solar = add_factor(engine, "Solar", "kWh", gwp=0.05)
    target = {"kind": "category", "category": "Electricity (Service related)"}
    gwp = preview(client, dp, reduce("Electricity", 20), switch(target, solar, 50))[
        "gwp100"
    ]
    assert [m["delta"] for m in gwp["measures"]] == pytest.approx(
        [-0.1008656, -0.176064]
    )
    assert gwp["scenario"] == pytest.approx(GWP - 0.1008656 - 0.176064)


def test_switch_converts_units_by_definition_or_skips(client, engine):
    dp = build(engine)
    per_mj = add_factor(engine, "Heat MJ", "MJ", gwp=0.1)  # 1 kWh = 3.6 MJ
    per_unit = add_factor(engine, "Per piece", "unit", gwp=1.0)  # kg 换不成 unit
    elec = {"kind": "activities", "activity_ids": [activity_id(engine, "Electricity")]}
    paper = {"kind": "activities", "activity_ids": [activity_id(engine, "Paper")]}
    gwp = preview(client, dp, switch(elec, per_mj), switch(paper, per_unit))["gwp100"]
    assert gwp["measures"][0]["delta"] == pytest.approx(
        1200 * 3.6 * 0.1 / REFERENCE - 0.50016
    )
    assert gwp["measures"][1] == {
        "delta": 0,
        "flows": 1,
        "skipped": {"unit_mismatch": 1},
    }


def test_flows_not_in_the_results_do_not_change(client, engine):
    dp = build(engine)
    laptop = {
        "kind": "activities",
        "activity_ids": [activity_id(engine, "Laptop")],
    }  # 还没审核
    gwp = preview(
        client, dp, {"target": laptop, "change": {"kind": "reduce", "percent": 50}}
    )["gwp100"]
    assert gwp["measures"][0] == {"delta": 0, "flows": 0, "skipped": {}}


def test_invalid_measures_are_refused(client, engine):
    dp = build(engine)
    other = {"kind": "activities", "activity_ids": [99999]}
    r = client.post(
        f"/api/v1/datapoints/{dp}/scenarios/preview",
        json={"measures": [reduce("Electricity", 10) | {"target": other}]},
    )
    assert r.status_code == 422 and r.json()["code"] == "invalid_scenario"
    r = client.post(
        f"/api/v1/datapoints/{dp}/scenarios/preview",
        json={"measures": [reduce("Electricity", 150)]},
    )
    assert r.status_code == 422
    r = client.post(
        f"/api/v1/datapoints/{dp}/scenarios/preview",
        json={
            "measures": [
                {
                    "target": {"kind": "category", "category": "Waste"},
                    "change": {"kind": "switch", "percent": 10},
                }
            ]
        },
    )
    assert r.status_code == 422


def test_save_list_update_delete_with_audit(client, engine):
    dp = build(engine)
    r = client.post(
        f"/api/v1/datapoints/{dp}/scenarios",
        json={"name": " Less power ", "measures": [reduce("Electricity", 20)]},
    )
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert r.json()["name"] == "Less power"
    listed = client.get(f"/api/v1/datapoints/{dp}/scenarios").json()
    assert [s["name"] for s in listed["scenarios"]] == ["Less power"]
    targets = {t["category"]: t["flows"] for t in listed["targets"]}
    assert targets["Electricity"] == 2 and targets["Electricity (Office)"] == 1
    assert targets["Materials and equipment"] == 2

    r = client.put(
        f"/api/v1/scenarios/{sid}", json={"measures": [reduce("Electricity", 10)]}
    )
    assert r.json()["results"][0]["change"] == pytest.approx(-0.0504328)
    assert client.delete(f"/api/v1/scenarios/{sid}").status_code == 204
    assert client.get(f"/api/v1/datapoints/{dp}/scenarios").json()["scenarios"] == []
    with Session(engine) as s:
        actions = s.scalars(
            select(AuditLog.action).where(AuditLog.entity == "scenario")
        ).all()
    assert actions == ["create", "update", "delete"]


def test_reviewers_can_preview_but_not_save(client, engine):
    dp = build(engine)
    reviewer = type(TEST_USER)(**{**vars(TEST_USER), "role": UserRole.REVIEWER})
    app.dependency_overrides[current_user] = lambda: reviewer
    assert (
        client.post(
            f"/api/v1/datapoints/{dp}/scenarios/preview",
            json={"measures": [reduce("Electricity", 5)]},
        ).status_code
        == 200
    )
    r = client.post(
        f"/api/v1/datapoints/{dp}/scenarios", json={"name": "x", "measures": []}
    )
    assert r.status_code == 403


def test_saved_scenario_survives_deleted_activities_and_study_delete(client, engine):
    dp = build(engine)
    paper = activity_id(engine, "Paper")
    client.post(
        f"/api/v1/datapoints/{dp}/scenarios",
        json={
            "name": "s",
            "measures": [
                reduce("Electricity", 20),
                {
                    "target": {"kind": "activities", "activity_ids": [paper]},
                    "change": {"kind": "reduce", "percent": 50},
                },
            ],
        },
    )
    with Session(engine) as s:  # 模拟重新导入后这条活动不在了
        delete_mappings(s, select(Activity.id).where(Activity.id == paper))
        s.execute(delete(Activity).where(Activity.id == paper))
        s.commit()
    listed = client.get(f"/api/v1/datapoints/{dp}/scenarios").json()
    assert len(listed["scenarios"][0]["results"][0]["measures"]) == 1
    with Session(engine) as s:
        delete_datapoint(s, s.get(Datapoint, dp))
        s.commit()
        assert s.scalars(select(Scenario)).all() == []


def test_ask_what_if_tool_and_saved_scenarios(client, engine):
    from app.agent.ask import TOOLS, Context, load_results

    dp = build(engine)
    client.post(
        f"/api/v1/datapoints/{dp}/scenarios",
        json={"name": "Less power", "measures": [reduce("Electricity", 20)]},
    )
    with Session(engine) as s:
        d = s.get(Datapoint, dp)
        result, _ = load_results(s, d)
        ctx = Context(session=s, dp=d, result=result)
        out = TOOLS["what_if"].run(
            ctx, {"target_category": "Electricity", "reduce_percent": 20}
        )
        assert out["what_if"]["activities_changed"] == 2
        assert out["what_if"]["change_in_total_amount"] == pytest.approx(
            -0.1008656, rel=1e-3
        )
        assert out["what_if"]["change_in_total"] == "-14.6%"
        assert out["saved_scenarios"][0]["name"] == "Less power"
        assert out["saved_scenarios"][0]["measures"][0]["measure"] == (
            "Electricity: use 20% less"
        )
        # 只问存的情景：不带 reduce_percent
        assert "what_if" not in TOOLS["what_if"].run(ctx, {})
