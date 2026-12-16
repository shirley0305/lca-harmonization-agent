"""测试手动录入因子（FR-10 第 5 个审核操作）和“同一活动用同一因子”（FR-19）。

和 test_api_review.py 共用测试环境（样例因子库 + FakeLLM：排序总是选第 1 个候选）。
"""

# ruff: noqa: F811
# ↑ 测试环境 client 写在 test_api_mappings.py，导入后 pytest 按参数名交给下面的测试

import pytest
from test_api_inventory import new_datapoint, set_stages, upload
from test_api_mappings import client  # noqa: F401
from test_api_review import matched, rows_by_name

from app.agent.memory import MEMORY_CONFIDENCE

ENTERED = {
    "name": "Supplier PCF: recycled laptop",
    "unit": "unit",
    "values": {"gwp100": 120.5},
    "geography": " SG ",
    "reference": "Supplier product carbon footprint report, 2025",
}


def enter(client, mapping_id, manual=ENTERED):
    return client.patch(
        f"/api/v1/mappings/{mapping_id}", json={"action": "manual", "manual": manual}
    )


def test_a_manual_factor_is_saved_to_the_library_chosen_and_logged(client):
    dp, rows = matched(client)
    electricity = rows["Electricity (laptop)"]
    agent_first = electricity["chosen"]["id"]

    r = enter(client, electricity["id"], ENTERED | {"unit": "kWh"})
    assert r.status_code == 200, r.text
    row = r.json()
    assert row["status"] == "approved" and row["changed_from_agent"] is True
    chosen = row["chosen"]
    assert chosen["id"] != agent_first
    assert chosen["code"] == "M0001" and chosen["source"] == "Researcher-entered"
    assert chosen["geography"] == "SG"  # 去掉多余空格
    assert row["confidence"] is None  # 不是 Agent 的建议

    # 存进了因子库：别的活动也能搜到、再用
    found = client.get("/api/v1/factors?q=supplier recycled").json()
    assert [f["code"] for f in found] == ["M0001"]
    # 编号接着往下编
    second = enter(client, rows["Waste (laptop)"]["id"], ENTERED | {"name": "Other"})
    assert second.json()["chosen"]["code"] == "M0002"

    # 审计日志：一条 manual 记录，带录入的名字、单位、值和来源
    log = client.get(f"/api/v1/datapoints/{dp}/audit-log").json()
    entry = next(
        e
        for e in log
        if e["action"] == "manual" and e["activity"] == "Electricity (laptop)"
    )
    entered = entry["after"]["manual_factor"]
    assert entered["values"] == {"gwp100": 120.5}
    assert entered["reference"] == ENTERED["reference"]
    assert entry["after"]["chosen_factor_id"] == chosen["id"]


def test_the_manual_value_is_used_in_the_results(client):
    dp, rows = matched(client)
    electricity = rows["Electricity (laptop)"]
    enter(
        client, electricity["id"], ENTERED | {"unit": "kWh", "values": {"gwp100": 0.5}}
    )
    stages = client.get(f"/api/v1/datapoints/{dp}/goal-scope").json()["stages"]
    set_stages(client, dp, stages)  # 功能单位 + 选 GWP100，结果才算得出来
    results = client.get(f"/api/v1/datapoints/{dp}/results").json()
    flows = [
        f
        for s in results["stages"]
        for p in s["processes"]
        for f in p["flows"]
        if f["activity_id"] == electricity["activity_id"]
    ]
    (flow,) = flows
    assert flow["factor"]["code"] == "M0001"
    expected = flow["converted_quantity"] * 0.5 / results["reference_amount"]
    assert flow["impacts"]["gwp100"] == pytest.approx(expected)


@pytest.mark.parametrize(
    "manual, code",
    [
        (None, "manual_factor_required"),
        (ENTERED | {"values": {"no_such_category": 1}}, "unknown_category"),
        (ENTERED | {"values": {}}, "invalid_input"),
        (ENTERED | {"reference": "   "}, "invalid_input"),
        (ENTERED | {"name": ""}, "invalid_input"),
    ],
)
def test_manual_factor_errors_save_nothing(client, manual, code):
    _, rows = matched(client)
    electricity = rows["Electricity (laptop)"]
    body = {"action": "manual"} | ({"manual": manual} if manual is not None else {})
    r = client.patch(f"/api/v1/mappings/{electricity['id']}", json=body)
    assert r.status_code == 422 and r.json()["code"] == code, r.text
    assert client.get("/api/v1/factors?q=supplier").json() == []


def test_fr19_an_accepted_factor_is_reused_for_the_same_activity_in_another_datapoint(
    client,
):
    _, rows = matched(client)
    electricity = rows["Electricity (laptop)"]
    # 第一份研究：直接接受 Agent 的第 1 名（以前这种不记，下次 LLM 可能选成别的）
    client.patch(f"/api/v1/mappings/{electricity['id']}", json={"action": "accept"})

    # 第二份研究导入同样的文件：第 1 名来自记忆（不是 LLM），就是上次审核过的因子
    dp2 = new_datapoint(client)
    upload(client, dp2)
    client.post(f"/api/v1/datapoints/{dp2}/runs", json={"kind": "match"})
    again = rows_by_name(client, dp2)["Electricity (laptop)"]
    assert again["chosen"]["id"] == electricity["chosen"]["id"]
    first = again["suggestions"][0]
    assert (
        first["confidence"] == MEMORY_CONFIDENCE and "earlier review" in first["reason"]
    )


# ---- 12/15：Emission factors 页加因子、按来源筛选 ----


def test_a_factor_can_be_added_to_the_library_without_an_activity(client):
    r = client.post("/api/v1/factors", json=ENTERED)
    assert r.status_code == 201, r.text
    added = r.json()
    assert (added["code"], added["source"]) == ("M0001", "Researcher-entered")

    # 按来源看：不输入搜索词也能列出研究员加的因子
    mine = client.get("/api/v1/factors?source=Researcher-entered").json()
    assert [f["code"] for f in mine] == ["M0001"]
    sources = {
        s["name"]: s["factors"] for s in client.get("/api/v1/factor-sources").json()
    }
    assert sources["Researcher-entered"] == 1
    assert all(n > 0 for n in sources.values())  # 只列库里有因子的来源

    # 搜索词和来源都没有 → 空列表（不把整个库倒出来）
    assert client.get("/api/v1/factors").json() == []


def test_adding_a_factor_checks_the_input(client):
    bad = client.post(
        "/api/v1/factors", json=ENTERED | {"values": {"not_a_category": 1}}
    )
    assert bad.status_code == 422 and bad.json()["code"] == "unknown_category"
    assert (
        client.post("/api/v1/factors", json=ENTERED | {"reference": " "}).status_code
        == 422
    )
    assert client.get("/api/v1/factors?source=Researcher-entered").json() == []
