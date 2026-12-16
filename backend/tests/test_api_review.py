"""测试审核页的接口（#9）：排序和提醒、逐行审核、批量确认、搜索因子库、审计日志。

和 test_api_mappings.py 共用同一个测试环境（样例因子库 + FakeLLM：排序总是选第 1 个候选，置信度 0.8）。
样例 Matrix：Laptop（两个阶段，各一条）、Electricity (laptop)、Waste (laptop)。
"""

# ruff: noqa: F811
# ↑ 测试环境 client 写在 test_api_mappings.py，导入后 pytest 按参数名交给下面的测试；
#   参数和导入同名是故意的，不算重复定义

import pytest
from sqlalchemy import select
from test_api_inventory import new_datapoint, upload
from test_api_mappings import client  # noqa: F401

from app.agent.llm import FakeLLM, LLMError
from app.agent.match import EXPAND_PROMPT
from app.api.runs import get_llm_factory
from app.main import app


def matched(client, sort="activity"):
    """建一个 datapoint、导入、跑匹配；返回 (datapoint id, {活动名: 行})。"""
    dp = new_datapoint(client)
    upload(client, dp)
    r = client.post(f"/api/v1/datapoints/{dp}/runs", json={"kind": "match"})
    assert r.status_code == 202, r.text
    return dp, rows_by_name(client, dp, sort)


def rows_by_name(client, dp, sort="activity"):
    names = {
        a["id"]: a["name"]
        for a in client.get(f"/api/v1/datapoints/{dp}/activities").json()
    }
    rows = client.get(f"/api/v1/datapoints/{dp}/mappings?sort={sort}").json()
    return {names[m["activity_id"]]: m for m in rows}


def review(client, mapping_id, action, factor_id=None):
    body = {"action": action}
    if factor_id is not None:
        body["factor_id"] = factor_id
    return client.patch(f"/api/v1/mappings/{mapping_id}", json=body)


def test_rows_say_why_they_need_attention_and_can_be_sorted_first(client):
    dp, rows = matched(client)
    electricity = rows["Electricity (laptop)"]
    assert electricity["confidence"] == 0.8
    assert electricity["attention"] == ["low_confidence"]  # 0.8 < 0.9
    laptop = rows["Laptop"]
    assert laptop["attention"] == ["no_suitable_factor"]

    # 接受电力之后它就不需要注意了，排到最后
    review(client, electricity["id"], "accept")
    ordered = client.get(f"/api/v1/datapoints/{dp}/mappings?sort=attention").json()
    assert ordered[-1]["id"] == electricity["id"]
    assert ordered[-1]["attention"] == []
    assert all(m["attention"] for m in ordered[:-1])
    bad = client.get(f"/api/v1/datapoints/{dp}/mappings?sort=random")
    assert bad.status_code == 422


def test_each_review_action_updates_the_row_and_writes_the_audit_log(client):
    dp, rows = matched(client)
    electricity = rows["Electricity (laptop)"]
    first = electricity["chosen"]["id"]

    accepted = review(client, electricity["id"], "accept").json()
    assert accepted["status"] == "approved" and accepted["reviewed_at"]
    assert accepted["changed_from_agent"] is False

    # 从因子库搜一个别的因子换上
    found = client.get("/api/v1/factors?q=electricity").json()
    other = next(f for f in found if f["id"] != first)
    chosen = review(client, electricity["id"], "choose", other["id"]).json()
    assert chosen["chosen"]["id"] == other["id"] and chosen["confidence"] is None
    assert chosen["changed_from_agent"] is True

    none = review(client, electricity["id"], "no_suitable").json()
    assert none["status"] == "rejected" and none["chosen"] is None

    reopened = review(client, electricity["id"], "reopen").json()
    assert reopened["status"] == "suggested" and reopened["reviewed_at"] is None

    log = client.get(f"/api/v1/datapoints/{dp}/audit-log").json()
    assert [e["action"] for e in log] == ["accept", "choose", "no_suitable", "reopen"]
    assert {e["activity"] for e in log} == {"Electricity (laptop)"}
    assert log[1]["before"]["chosen_factor_id"] == first
    assert log[1]["after"]["chosen_factor_id"] == other["id"]
    assert log[1]["after"]["suggestions"][0]["factor_id"] == first  # Agent 当时的建议
    assert log[0]["actor"] == "researcher"
    assert log[0]["at"].endswith(("Z", "+00:00"))


def test_review_errors(client):
    _, rows = matched(client)
    electricity = rows["Electricity (laptop)"]
    assert review(client, 999, "accept").status_code == 404
    r = review(client, electricity["id"], "choose")
    assert r.status_code == 422 and r.json()["code"] == "factor_required"
    r = review(client, electricity["id"], "choose", 999)
    assert r.json()["code"] == "unknown_factor"
    r = review(client, electricity["id"], "reopen")  # 还没审核过
    assert r.status_code == 409
    assert review(client, electricity["id"], "approve").status_code == 422


def test_accepting_the_agents_no_suitable_factor_confirms_it(client):
    _, rows = matched(client)
    laptop = rows["Laptop"]
    r = review(client, laptop["id"], "accept").json()
    assert r["status"] == "rejected" and r["no_suitable_factor"] is True
    assert r["changed_from_agent"] is False  # Agent 也说没有


def test_failed_rows_cannot_be_accepted_but_a_factor_can_be_chosen(client):
    def rank_fails(system, user):
        if system == EXPAND_PROMPT:
            raise LLMError("down")
        raise LLMError("down")

    app.dependency_overrides[get_llm_factory] = lambda: lambda: FakeLLM(rank_fails)
    dp, rows = matched(client)
    electricity = rows["Electricity (laptop)"]
    assert electricity["no_suggestion"] and electricity["attention"] == [
        "no_suggestion"
    ]
    r = review(client, electricity["id"], "accept")
    assert r.status_code == 422 and r.json()["code"] == "nothing_to_accept"

    factor = client.get("/api/v1/factors?q=S0001").json()[0]
    r = review(client, electricity["id"], "choose", factor["id"]).json()
    assert r["status"] == "approved" and r["no_suggestion"] is False  # 问题已解决
    # “只补缺的”重新运行不会再碰它
    run = client.post(
        f"/api/v1/datapoints/{dp}/runs", json={"kind": "match", "scope": "missing"}
    ).json()
    assert client.get(f"/api/v1/runs/{run['id']}").json()["total"] < len(rows)
    assert (
        rows_by_name(client, dp)["Electricity (laptop)"]["chosen"]["id"] == factor["id"]
    )


def test_batch_confirm_accepts_the_selected_open_rows(client):
    dp, rows = matched(client)
    ids = [m["id"] for m in rows.values()]
    review(client, rows["Electricity (laptop)"]["id"], "no_suitable")
    r = client.post(
        f"/api/v1/datapoints/{dp}/mappings/confirm", json={"mapping_ids": ids}
    )
    assert r.status_code == 200, r.text
    assert r.json()["skipped"] == [rows["Electricity (laptop)"]["id"]]  # 已审核过
    assert r.json()["confirmed"] == len(ids) - 1
    after = rows_by_name(client, dp)
    assert after["Electricity (laptop)"]["status"] == "rejected"  # 没被批量操作改回去
    assert all(m["status"] != "suggested" for m in after.values())
    actions = [
        e["action"] for e in client.get(f"/api/v1/datapoints/{dp}/audit-log").json()
    ]
    assert actions.count("batch_accept") == len(ids) - 1


def test_batch_confirm_refuses_rows_of_another_datapoint(client):
    dp, rows = matched(client)
    _, other_rows = matched(client)
    mixed = [rows["Laptop"]["id"], next(iter(other_rows.values()))["id"]]
    r = client.post(
        f"/api/v1/datapoints/{dp}/mappings/confirm", json={"mapping_ids": mixed}
    )
    assert r.status_code == 422 and r.json()["code"] == "mapping_not_in_datapoint"
    assert rows_by_name(client, dp)["Laptop"]["status"] == "suggested"  # 整批都没做
    empty = client.post(
        f"/api/v1/datapoints/{dp}/mappings/confirm", json={"mapping_ids": []}
    )
    assert empty.status_code == 422
    missing = client.post(
        "/api/v1/datapoints/999/mappings/confirm", json={"mapping_ids": [1]}
    )
    assert missing.status_code == 404


def test_factor_search(client):
    names = [f["name"] for f in client.get("/api/v1/factors?q=ELECTRICITY").json()]
    assert names[0] == "Grid electricity (synthetic)"  # 短名字在前
    assert set(names) == {
        "Grid electricity (synthetic)",
        "market for electricity (synthetic)",
    }
    both = client.get("/api/v1/factors?q=grid synthetic").json()
    assert {f["code"] for f in both} == {"S0001", "L001"}  # 每个词都要出现
    by_code = client.get("/api/v1/factors?q=e00002").json()
    assert [f["code"] for f in by_code] == ["E00002"]
    only_eco = client.get("/api/v1/factors?q=electricity&source=ecoinvent").json()
    assert [f["code"] for f in only_eco] == ["E00001"]
    assert client.get("/api/v1/factors?q=100%").json() == []  # % 不是通配符
    assert (
        client.get("/api/v1/factors?q=").json() == []
    )  # 12/15：空搜索词 = 空列表（可以只按来源筛选）


def test_category_changes_are_in_the_audit_log(client):
    dp = new_datapoint(client)
    upload(client, dp)
    act = client.get(f"/api/v1/datapoints/{dp}/activities").json()[0]
    categories = client.get("/api/v1/categories").json()
    client.patch(f"/api/v1/activities/{act['id']}", json={"category": categories[0]})
    client.patch(f"/api/v1/activities/{act['id']}", json={"category": categories[0]})
    log = client.get(f"/api/v1/datapoints/{dp}/audit-log").json()
    assert len(log) == 1  # 没变就不记
    assert log[0]["entity"] == "activity" and log[0]["action"] == "set_category"
    assert log[0]["before"] == {"category": None}
    assert log[0]["after"] == {"category": categories[0]}
    assert client.get("/api/v1/datapoints/999/audit-log").status_code == 404


def test_a_factor_in_another_unit_is_flagged(client):
    _, rows = matched(client)
    electricity = rows["Electricity (laptop)"]  # kWh
    water = client.get("/api/v1/factors?q=E00002").json()[0]  # kg
    review(client, electricity["id"], "choose", water["id"])
    reopened = review(client, electricity["id"], "reopen").json()
    assert "unit_mismatch" in reopened["attention"]


def put_conversion(client, mapping_id, factor, source="Supplier datasheet"):
    return client.put(
        f"/api/v1/mappings/{mapping_id}/conversion",
        json={"factor": factor, "source": source},
    )


def test_a_conversion_between_different_quantities_is_entered_with_its_source(client):
    dp, rows = matched(client)
    electricity = rows["Electricity (laptop)"]  # 2 kWh
    water = client.get("/api/v1/factors?q=E00002").json()[0]  # kg：不同的量
    row = review(client, electricity["id"], "choose", water["id"]).json()
    assert row["conversion"] is None and row["converted_quantity"] is None
    assert row["attention"] == ["unit_mismatch"]  # 已审核也提醒：缺换算算不出结果

    row = put_conversion(client, electricity["id"], 0.5).json()
    assert row["conversion"] == {
        "from_unit": "kWh",
        "to_unit": "kg",
        "factor": 0.5,
        "source": "Supplier datasheet",
        "automatic": False,
    }
    assert row["converted_quantity"] == 1.0 and row["attention"] == []

    # 换回同单位的因子：不再需要换算（旧的对不上了，自动不用）
    grid = client.get("/api/v1/factors?q=S0001").json()[0]
    row = review(client, electricity["id"], "choose", grid["id"]).json()
    assert row["conversion"] is None and row["converted_quantity"] == 2.0

    row = review(client, electricity["id"], "choose", water["id"]).json()
    assert row["conversion"]["factor"] == 0.5  # 再换回 kg 的因子，之前填的又对得上
    row = client.delete(f"/api/v1/mappings/{electricity['id']}/conversion").json()
    assert row["conversion"] is None

    actions = [
        e["action"] for e in client.get(f"/api/v1/datapoints/{dp}/audit-log").json()
    ]
    assert "set_conversion" in actions and "remove_conversion" in actions
    entry = next(
        e
        for e in client.get(f"/api/v1/datapoints/{dp}/audit-log").json()
        if e["action"] == "set_conversion"
    )
    assert entry["after"]["conversion"] == "1 kWh = 0.5 kg (Supplier datasheet)"


def test_conversion_errors(client):
    _, rows = matched(client)
    electricity, laptop = rows["Electricity (laptop)"], rows["Laptop"]
    assert put_conversion(client, 999, 1).status_code == 404
    r = put_conversion(client, laptop["id"], 1)  # 没有因子
    assert r.json()["code"] == "no_factor"
    r = put_conversion(client, electricity["id"], 1)  # kWh = kWh
    assert r.json()["code"] == "same_unit"
    assert put_conversion(client, electricity["id"], 0).status_code == 422
    assert put_conversion(client, electricity["id"], 1, source="").status_code == 422
    r = client.delete(f"/api/v1/mappings/{electricity['id']}/conversion")
    assert r.status_code == 404


def test_units_of_the_same_quantity_are_converted_by_definition(client):
    from app.db import get_session
    from app.models import EmissionFactor

    session = next(app.dependency_overrides[get_session]())
    grid = session.scalars(
        select(EmissionFactor).where(EmissionFactor.code == "S0001")
    ).one()
    session.add(
        EmissionFactor(
            code="T0001",
            factor_source_id=grid.factor_source_id,
            name="Electricity in MJ (synthetic)",
            unit="MJ",
        )
    )
    session.commit()
    _, rows = matched(client)
    electricity = rows["Electricity (laptop)"]  # 2 kWh
    mj = client.get("/api/v1/factors?q=T0001").json()[0]
    row = review(client, electricity["id"], "choose", mj["id"]).json()
    assert row["conversion"]["automatic"] is True
    assert row["conversion"]["source"] == "Unit definition: 1 kWh = 3.6 MJ"
    assert row["converted_quantity"] == pytest.approx(7.2)
    assert row["attention"] == []
    r = put_conversion(client, electricity["id"], 3.0)
    assert r.json()["code"] == "converted_by_definition"


def test_process_map_shows_every_flow_once_with_its_quantity_and_factor_status(client):
    dp, rows = matched(client)
    review(client, rows["Electricity (laptop)"]["id"], "accept")
    review(client, rows["Waste (laptop)"]["id"], "no_suitable")
    acts = client.get(f"/api/v1/datapoints/{dp}/activities").json()
    m = client.get(f"/api/v1/datapoints/{dp}/process-map").json()
    # 每条活动在图上恰好一次，数量和单位与活动清单一致（#18 验收清单最后一条）
    assert sorted(f["id"] for f in m["flows"]) == sorted(a["id"] for a in acts)
    by_id = {f["id"]: f for f in m["flows"]}
    for a in acts:
        assert (by_id[a["id"]]["quantity"], by_id[a["id"]]["unit"]) == (
            a["std_quantity"],
            a["std_unit"],
        )
    assert len({p["id"] for p in m["processes"]}) == len(m["processes"])
    status = {f["name"]: f["mapping_status"] for f in m["flows"]}
    assert status["Electricity (laptop)"] == "approved"
    assert status["Waste (laptop)"] == "rejected"
    assert status["Laptop"] == "suggested"
