"""测试结果解读（M6，#19）：热点、贡献最大的 flow、完整性。

用 test_api_results.py 的虚构数据集（手算过程写在那里）。每功能单位的 GWP（参考流 1000）：
  Operations：Electricity (Service related) 0.50016、Electricity (Office) 0.004168（Cooling）、
              Transport (Service related) 0.143013（Diesel）、Materials and equipment (Office) 0.03891（Water）
  Preparation：Materials and equipment (Office) 0.0026（Paper）
  合计 0.688851
"""

# ruff: noqa: F811
# ↑ 测试环境 client / engine 写在 test_api_results.py，导入后 pytest 按参数名交给下面的测试

import pytest
from test_api_results import HAND_GWP, REFERENCE, build, client, engine  # noqa: F401

TOTAL = HAND_GWP / REFERENCE


def get(client, dp, query=""):
    r = client.get(f"/api/v1/datapoints/{dp}/interpretation{query}")
    assert r.status_code == 200, r.text
    return r.json()


def grid(hotspot):
    return {(c["stage"], c["category"]): c["value"] for c in hotspot["cells"]}


def test_tier1_hotspots_by_stage_and_category_sum_to_the_total(client, engine):
    body = get(client, build(engine))
    assert body["category"] == "gwp100" and body["unit"] == "kg CO2-eq"
    assert body["total"] == pytest.approx(TOTAL)
    t1 = body["tier1"]
    assert t1["stages"] == ["Preparation", "Operations", "No stage"]
    assert t1["categories"] == ["Materials and equipment", "Electricity", "Transport"]
    cells = grid(t1)
    assert cells[("Operations", "Electricity")] == pytest.approx(0.50016 + 0.004168)
    assert cells[("Operations", "Transport")] == pytest.approx(0.143013)
    assert cells[("Operations", "Materials and equipment")] == pytest.approx(0.03891)
    assert cells[("Preparation", "Materials and equipment")] == pytest.approx(0.0026)
    assert sum(cells.values()) == pytest.approx(TOTAL)


def test_tier2_keeps_the_scope_and_also_sums_to_the_total(client, engine):
    t2 = get(client, build(engine))["tier2"]
    cells = grid(t2)
    assert cells[("Operations", "Electricity (Service related)")] == pytest.approx(
        0.50016
    )
    assert cells[("Operations", "Electricity (Office)")] == pytest.approx(0.004168)
    assert t2["categories"][0].startswith("Materials and equipment")
    assert sum(cells.values()) == pytest.approx(TOTAL)


def test_top_contributors_are_sorted_with_their_share(client, engine):
    dp = build(engine)
    body = get(client, dp, "?top=2")
    top = body["top_contributors"]
    assert [c["name"] for c in top] == ["Electricity", "Diesel"]
    assert top[0]["share"] == pytest.approx(0.50016 / TOTAL)
    assert top[0]["stage"] == "Operations"
    assert top[0]["category"] == "Electricity (Service related)"
    all_ = get(client, dp)["top_contributors"]
    assert [c["name"] for c in all_] == [
        "Electricity",
        "Diesel",
        "Water",
        "Cooling",
        "Paper",
    ]


def test_completeness_lists_each_flow_that_is_not_counted(client, engine):
    dp = build(engine)
    body = get(client, dp)
    names = {r: [f["name"] for f in flows] for r, flows in body["missing"].items()}
    assert names == {
        "not_reviewed": ["Laptop"],
        "no_suitable_factor": ["Waste"],
        "unit_mismatch": ["Fuel"],
        "not_matched": ["Unknown"],
    }
    unknown = body["missing"]["not_matched"][0]
    assert unknown["stage"] == "No stage" and isinstance(unknown["activity_id"], int)
    coverage = {c["code"]: c["coverage"] for c in body["coverage"]}
    assert coverage["gwp100"]["with_value"] == 5
    assert coverage["ced_total"]["with_value"] == 4
    # 换成 CED：SEFR 水的因子没有 CED 值 → 多一条 no_value
    ced = get(client, dp, "?category=ced_total")
    assert [f["name"] for f in ced["missing"]["no_value"]] == ["Water"]
    assert sum(grid(ced["tier1"]).values()) == pytest.approx(14224 / REFERENCE)


def test_errors(client, engine):
    dp = build(engine)
    r = client.get(f"/api/v1/datapoints/{dp}/interpretation?category=nope")
    assert r.status_code == 422 and r.json()["code"] == "unknown_impact_category"
    assert client.get("/api/v1/datapoints/999/interpretation").status_code == 404
