"""测试导出（M5，#12）：Excel + JSON、Summary 按 LCA 四步、没审核的行先提醒再标出、每个因子可追溯。

用 test_api_results.py 的虚构数据集（手算过程写在那里）：9 条 flow，Laptop 待审、Unknown 没匹配。
"""

# ruff: noqa: F811
# ↑ 测试环境 client / engine 写在 test_api_results.py，导入后 pytest 按参数名交给下面的测试

from io import BytesIO

import pytest
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_api_results import HAND_GWP, REFERENCE, build, client, engine  # noqa: F401

from app.models import (
    Activity,
    AgentRun,
    Datapoint,
    EfMapping,
    MappingSuggestion,
    Project,
)


def export(client, dp, query=""):
    return client.get(f"/api/v1/datapoints/{dp}/export{query}")


def by_flow(rows):
    return {r["flow"]: r for r in rows}


def test_unreviewed_rows_are_counted_and_refused_unless_allowed(client, engine):
    dp = build(engine)
    r = export(client, dp)
    assert r.status_code == 409
    body = r.json()
    assert body["code"] == "unreviewed_rows" and body["unreviewed"] == 2
    assert export(client, dp, "?format=json").status_code == 409
    assert export(client, dp, "?allow_open=true").status_code == 200


def test_json_has_every_flow_with_its_factor_value_and_result(client, engine):
    dp = build(engine)
    r = export(client, dp, "?format=json&allow_open=true")
    assert r.status_code == 200
    assert 'filename="D1_lca_export.json"' in r.headers["content-disposition"]
    data = r.json()
    acts = by_flow(data["activities"])
    assert len(acts) == 9
    assert acts["Laptop"]["flag"] == "NOT REVIEWED"
    assert acts["Unknown"]["flag"] == "NOT REVIEWED"
    assert acts["Electricity"]["flag"] is None
    assert acts["Paper"]["standard_quantity"] == 2 and acts["Paper"]["unit"] == "g"

    lcia = by_flow(data["lcia"])
    elec = lcia["Electricity"]["values"]["gwp100"]
    assert elec["factor_value"] == pytest.approx(0.4168)
    assert elec["result_per_fu"] == pytest.approx(0.50016)
    assert lcia["Diesel"]["conversion_source"] == "Diesel LHV"
    water_ced = lcia["Water"]["values"]["ced_total"]
    assert water_ced["result_per_fu"] is None
    assert water_ced["not_counted"] == "the factor has no value for this category"


def test_summary_follows_the_four_lca_phases(client, engine):
    data = export(client, build(engine), "?format=json&allow_open=true").json()
    s = data["summary"]
    assert list(s) == [
        "goal_and_scope",
        "inventory",
        "results",
        "hotspots",
        "completeness",
        "data_quality",  # S1：按 GWP100 贡献加权的 DQR（10/26）
        "uncertainty",  # FR-34：95% 范围（11/3）
        "limitations",
    ]
    assert s["goal_and_scope"]["system_boundary"] == ["Preparation", "Operations"]
    assert s["inventory"]["flows"] == 9
    gwp = next(r for r in s["results"] if r["code"] == "gwp100")
    assert gwp["per_functional_unit"] == pytest.approx(HAND_GWP / REFERENCE)
    hot = next(h for h in s["hotspots"] if h["code"] == "gwp100")
    assert sum(c["per_fu"] for c in hot["by_stage_and_tier1"]) == pytest.approx(
        HAND_GWP / REFERENCE
    )
    assert hot["top_contributors"][0]["flow"] == "Electricity"
    assert any("not reviewed" in t for t in s["limitations"])
    un = s["uncertainty"]
    assert un["category"] == "gwp100" and un["runs"] == 10_000
    assert un["low_2_5"] < HAND_GWP / REFERENCE < un["high_97_5"]


def test_every_exported_factor_is_traceable(client, engine):
    dp = build(engine)
    with Session(engine) as s:
        elec = s.scalar(select(Activity).where(Activity.raw_name == "Electricity"))
        m = s.scalar(select(EfMapping).where(EfMapping.activity_id == elec.id))
        run = AgentRun(datapoint_id=dp, kind="match")
        s.add(run)
        s.flush()
        s.add(
            MappingSuggestion(
                mapping_id=m.id,
                factor_id=m.chosen_factor_id,
                agent_run_id=run.id,
                rank=1,
                reason="Grid electricity in Singapore",
                confidence=0.95,
            )
        )
        s.commit()
        mapping_id = m.id
    # 研究员撤销再接受：审计日志里有一条决定
    client.patch(f"/api/v1/mappings/{mapping_id}", json={"action": "reopen"})
    assert (
        client.patch(
            f"/api/v1/mappings/{mapping_id}", json={"action": "accept"}
        ).status_code
        == 200
    )

    data = export(client, dp, "?format=json&allow_open=true").json()
    row = by_flow(data["audit"])["Electricity"]
    assert row["agent_suggestions"][0]["reason"] == "Grid electricity in Singapore"
    assert row["agent_suggestions"][0]["confidence"] == 0.95
    assert row["final_factor"] == "F1 Grid electricity"
    assert row["changed_from_agent"] is False
    assert row["reviewer"] == "researcher" and row["reviewed_at"]
    actions = [e["action"] for e in data["change_history"]]
    assert actions == ["reopen", "accept"]


def test_excel_has_the_sheets_and_flags_unreviewed_rows(client, engine):
    r = export(client, build(engine), "?allow_open=true")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    wb = load_workbook(BytesIO(r.content))
    assert wb.sheetnames == [
        "Summary",
        "Activity Table",
        "LCIA",
        "Audit Log",
        "Change History",
    ]
    summary = [
        str(c.value) for row in wb["Summary"].iter_rows() for c in row if c.value
    ]
    for heading in (
        "1. Goal and scope",
        "2. Inventory overview",
        "3. Results per impact category",
        "4. Hotspots (stage × Tier 1 category) and top contributors",
        "5. Completeness",
        "6. Limitations",
    ):
        assert heading in summary
    # 95% 范围（FR-34，11/3）
    assert any(t.startswith("95% range (GWP100") for t in summary)

    acts = wb["Activity Table"]
    assert "GHG scope" in [c.value for c in acts[1]]  # GHG scope 一列（FR-35）
    header = [c.value for c in acts[1]]
    rows = {
        r[header.index("Flow")]: r for r in acts.iter_rows(min_row=2, values_only=True)
    }
    assert rows["Laptop"][header.index("Flag")] == "NOT REVIEWED"
    laptop_row = next(
        i
        for i, r in enumerate(acts.iter_rows(min_row=2), start=2)
        if r[2].value == "Laptop"
    )
    assert acts.cell(row=laptop_row, column=1).fill.fgColor.rgb.endswith("FFF2CC")

    lcia = wb["LCIA"]
    header = [c.value for c in lcia[1]]
    col = header.index("GWP100 result (kg CO2-eq per FU)")
    rows = {r[2]: r for r in lcia.iter_rows(min_row=2, values_only=True)}
    assert rows["Electricity"][col] == pytest.approx(0.50016)  # 存的是完整数值
    cell = next(r for r in lcia.iter_rows(min_row=2) if r[2].value == "Electricity")[
        col
    ]
    assert cell.number_format == "#,##0.####"  # 只是显示时最多 4 位小数
    assert "Agent #1 reason" in [c.value for c in wb["Audit Log"][1]]


def test_errors(client, engine):
    assert export(client, 999).status_code == 404
    with Session(engine) as s:
        dp = Datapoint(project=Project(name="P"), name="empty")
        s.add(dp)
        s.commit()
        dp_id = dp.id
    r = export(client, dp_id)
    assert r.status_code == 409 and r.json()["code"] == "goal_scope_incomplete"
    assert export(client, dp_id, "?format=pdf").status_code == 422
