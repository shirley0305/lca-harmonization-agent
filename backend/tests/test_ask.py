"""结果问答（C1，FR-22）的测试：planner + tools 的循环、工具、防编造、接口。

用 test_api_results.py 的虚构数据集（手算写在那里）：每功能单位 GWP 合计 0.688851，
Electricity（Operations）0.50016 最大。LLM 用剧本式的假 LLM：按顺序回答，记下每次收到的 prompt。
"""

# ruff: noqa: F811
# ↑ 测试环境 client / engine 写在 test_api_results.py，导入后 pytest 按参数名交给下面的测试

import json
import re
from types import SimpleNamespace

import pytest
from conftest import TEST_USER
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_api_results import HAND_GWP, REFERENCE, build, client, engine  # noqa: F401

from app.agent.ask import MAX_STEPS, TOOLS, Context, ToolError, ask
from app.agent.llm import LLMError
from app.api.runs import get_llm_factory
from app.auth import current_user
from app.lcia import calculate
from app.main import app
from app.models import Activity, AuditLog, Datapoint, Project, UserRole


class Script:
    """按顺序给出回答的假 LLM；回答可以是函数（看 prompt 决定）。"""

    model = "script"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts: list[dict] = []

    def complete_json(self, system, user):
        self.prompts.append(json.loads(user))
        self.system = system
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return (reply(json.loads(user)) if callable(reply) else reply), 50


def use(llm):
    app.dependency_overrides[get_llm_factory] = lambda: lambda: llm
    return llm


def post(client, dp, question="Why is electricity the hotspot?"):
    return client.post(f"/api/v1/datapoints/{dp}/ask", json={"question": question})


def electricity_id(engine, dp):
    with Session(engine) as s:
        return s.scalars(
            select(Activity.id).where(
                Activity.datapoint_id == dp, Activity.raw_name == "Electricity"
            )
        ).one()


# ---------- 循环 ----------


def test_the_agent_looks_things_up_then_answers_with_its_sources(client, engine):
    dp = build(engine)
    elec = electricity_id(engine, dp)
    llm = use(
        Script(
            {"tool": "hotspots", "args": {}},
            {"tool": "find_activities", "args": {"text": "electric"}},
            {
                "answer": "Electricity in Operations is 0.5002 kg CO2-eq per functional unit, 73% of the total.",
                "activity_ids": [elec, 99999],  # 99999 没在工具结果里出现过：去掉
            },
        )
    )
    r = post(client, dp)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["answer"].startswith("Electricity in Operations")
    assert [(a["activity_id"], a["name"]) for a in body["activities"]] == [
        (elec, "Electricity")
    ]
    assert [s["tool"] for s in body["steps"]] == ["hotspots", "find_activities"]
    assert body["tokens"] == 150

    # 第 2 次提问时，LLM 看到了第 1 个工具的结果（数字来自代码，不是 LLM）
    hot = llm.prompts[1]["tool_results_so_far"][0]["result"]
    assert hot["total_per_functional_unit"] == pytest.approx(
        HAND_GWP / REFERENCE, rel=1e-3
    )
    assert hot["by_stage"][0]["stage"] == "Operations"
    found = llm.prompts[2]["tool_results_so_far"][1]["result"]["activities"]
    assert found[0]["id"] == elec and found[0]["share"] == "72.6%"
    # 系统提示列出了所有工具和默认指标
    assert all(name in llm.system for name in TOOLS) and "gwp100" in llm.system


def test_tool_mistakes_go_back_to_the_model(client, engine):
    dp = build(engine)
    llm = use(
        Script(
            {"tool": "magic", "args": {}},
            {"tool": "hotspots", "args": {"category": "nope"}},
            {"tool": "activity_details", "args": {"activity_id": "abc"}},
            {"answer": "I could not tell.", "activity_ids": []},
        )
    )
    body = post(client, dp).json()
    errors = [t["error"] for t in llm.prompts[-1]["tool_results_so_far"]]
    assert "Unknown tool 'magic'" in errors[0]
    assert "Unknown impact category 'nope'" in errors[1] and "gwp100" in errors[1]
    assert "activity_id must be a number" in errors[2]
    assert [s["error"] is not None for s in body["steps"]] == [True, True, True]


def test_after_the_last_tool_the_model_must_answer(client, engine):
    dp = build(engine)
    llm = use(
        Script(
            lambda p: (
                {"answer": "Done from what I saw."}
                if "instruction" in p
                else {"tool": "overview", "args": {}}
            )
        )
    )
    body = post(client, dp).json()
    assert len(body["steps"]) == MAX_STEPS and body["answer"] == "Done from what I saw."
    assert "instruction" in llm.prompts[-1] and len(llm.prompts) == MAX_STEPS + 1


# ---------- 工具（直接调用） ----------


@pytest.fixture
def ctx(engine):
    dp_id = build(engine)
    with Session(engine) as s:
        dp = s.get(Datapoint, dp_id)
        yield Context(s, dp, calculate(s, dp), "gwp100")


def test_tools_return_numbers_from_the_calculation(ctx):
    over = TOOLS["overview"].run(ctx, {})
    gwp = next(
        c for c in over["results_per_functional_unit"] if c["category"] == "gwp100"
    )
    assert gwp["per_functional_unit"] == pytest.approx(0.6889, rel=1e-3)
    assert gwp["activities_counted"] == "5 of 9" and over["stages"] == [
        "Preparation",
        "Operations",
    ]

    top = TOOLS["top_activities"].run(ctx, {"n": 2})["activities"]
    assert [a["name"] for a in top] == ["Electricity", "Diesel"]

    elec = top[0]["id"]
    details = TOOLS["activity_details"].run(ctx, {"activity_id": elec})
    assert details["result"]["factor"]["name"] == "Grid electricity"
    assert details["factor_review"]["status"] == "approved"
    # 给 LLM 的数字保留 4 位有效数字
    assert details["result"]["per_functional_unit"]["gwp100"] == pytest.approx(
        0.50016, rel=1e-3
    )
    assert "how_the_quantity_was_worked_out" not in details  # 矩阵导入的：没有推算过程

    # 审核进度、数据问题（任何一页都能问）
    review = TOOLS["review_status"].run(ctx, {})
    counts = [
        review[k]
        for k in (
            "approved",
            "waiting_for_review",
            "no_suitable_factor",
            "not_matched_yet",
        )
    ]
    assert counts == [6, 1, 1, 1]
    assert review["examples"]["not_matched_yet"][0]["name"] == "Unknown"
    assert TOOLS["data_issues"].run(ctx, {})["open_issues"] == 0

    missing = TOOLS["completeness"].run(ctx, {})["not_counted"]
    assert sum(v["activities"] for v in missing.values()) == 4
    sens = TOOLS["sensitivity"].run(ctx, {})
    assert sens["category"] == "gwp100" and sens["unit"] == "kg CO2-eq"
    for row in sens["activities"]:
        for alt in row["alternatives"]:
            change = alt["change_in_total"]
            assert change is None or re.fullmatch(
                r"[+-]\d+\.\d%", change
            )  # 写明是百分比
    # 矩阵导入的研究没有“假设”参数：如实说
    assert TOOLS["assumptions"].run(ctx, {})["assumptions"] == 0
    with pytest.raises(ToolError):
        TOOLS["find_activities"].run(ctx, {"text": ""})
    with pytest.raises(ToolError):
        TOOLS["activity_details"].run(ctx, {"activity_id": 99999})


def test_uncertainty_and_ghg_scope_tools(ctx):
    """11/3 补：问答也能回答“结果可信吗”“Scope 3 占多少”。"""
    u = TOOLS["uncertainty"].run(ctx, {})
    low, high = u["range_95_percent"]
    assert low < u["total_per_functional_unit"] < high
    assert re.fullmatch(r"-\d+\.\d% / \+\d+\.\d%", u["range_relative_to_total"])
    widest = u["widest_spread_first"]
    assert widest[0]["name"] == "Electricity"  # 占结果 73%，范围主要被它撑宽
    assert widest[0]["share_of_the_spread"].endswith("%")
    assert "1 best, 5 worst" in widest[0]["weakest_data_quality_score"]

    g = TOOLS["ghg_scopes"].run(ctx, {})
    scopes = {r["scope"]: r for r in g["by_scope"]}
    assert scopes["Scope 2"]["value"] > scopes["Scope 3"]["value"]  # 电最大
    assert sum(r["value"] for r in g["rows"]) == pytest.approx(
        g["total_per_functional_unit"], rel=1e-3
    )
    # 柴油（Transport (Service related)，单位 l）：数据里没写车是谁的 → 请研究员确认
    assert g["activities_to_check"]["count"] == 1
    assert g["activities_to_check"]["examples"][0]["name"] == "Diesel"
    # 每个 scope / 每一行都给出贡献最大的活动，回答的 “Based on” 能引用它（11/5）
    assert scopes["Scope 2"]["largest_activity"]["name"] == "Electricity"
    for r in g["rows"]:
        assert r["largest_activity"]["value"] <= r["value"] + 1e-9 or r["value"] < 0
    assert all(r["largest_activity"] is None for r in g["by_scope"] if not r["value"])
    assert ctx.seen[scopes["Scope 2"]["largest_activity"]["id"]] == "Electricity"


def test_charts_for_uncertainty_and_ghg_scope(ctx):
    from app.agent.ask import chart_from, pick_chart

    u = chart_from("uncertainty", TOOLS["uncertainty"].run(ctx, {}))
    assert u["rows"][0]["label"] == "Electricity" and "range" in u["title"]
    g = chart_from("ghg_scopes", TOOLS["ghg_scopes"].run(ctx, {}))
    assert g["rows"][0]["label"] == "Scope 2 · Purchased electricity"
    charts = {"top_activities": {"t": 1}, "uncertainty": u, "ghg_scopes": g}
    assert pick_chart("How reliable is the total?", charts) is u
    assert pick_chart("How much is Scope 3?", charts) is g


def test_the_model_sees_scrubbed_names_only(ctx):
    a = ctx.session.scalars(
        select(Activity).where(Activity.raw_name == "Electricity")
    ).one()
    a.name_scrubbed = "Electricity (company X office)".replace("company X", "[COMPANY]")
    a.raw_name = "Electricity (company X office)"
    out = TOOLS["find_activities"].run(ctx, {"text": "electric"})
    assert out["activities"][0]["name"] == "Electricity ([COMPANY] office)"
    llm = Script({"answer": "ok", "activity_ids": [a.id]})
    answer = ask(ctx.session, ctx.dp, ctx.result, "q", llm)
    assert answer.activities == []  # 没查过工具，不能引用


# ---------- 接口 ----------


def test_api_errors_and_audit(client, engine):
    dp = build(engine)
    use(Script({"answer": "ok"}))
    assert (
        client.post("/api/v1/datapoints/999/ask", json={"question": "x"}).status_code
        == 404
    )
    assert (
        client.post(f"/api/v1/datapoints/{dp}/ask", json={"question": ""}).status_code
        == 422
    )
    with Session(engine) as s:
        empty = Datapoint(project=Project(name="P"), name="empty")
        s.add(empty)
        s.commit()
        empty_id = empty.id
    # 还没有结果也能问：LLM 被告知原因，用到结果的工具如实说“还没有结果”
    llm = use(
        Script(
            {"tool": "hotspots", "args": {}},
            {"answer": "Set the goal and scope first."},
        )
    )
    r = client.post(
        f"/api/v1/datapoints/{empty_id}/ask",
        json={"question": "Is there a result yet?", "page": "inventory"},
    )
    assert (
        r.status_code == 200 and r.json()["answer"] == "Set the goal and scope first."
    )
    assert "no results yet" in llm.system and "Inventory page" in llm.system
    assert "No results yet" in llm.prompts[1]["tool_results_so_far"][0]["error"]

    class Down:
        model = "down"

        def complete_json(self, system, user):
            raise LLMError("LLM request failed: timeout")

    use(Down())
    r = post(client, dp)
    assert r.status_code == 503 and r.json()["code"] == "llm_unavailable"

    # 审核人也能问；每次提问记审计日志
    use(Script({"answer": "ok"}))
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(
        id=None, name="rex", email="rex@example.com",
        role=UserRole.REVIEWER, must_change_password=False,
    )  # fmt: skip
    assert post(client, dp, "What is the total?").status_code == 200
    app.dependency_overrides[current_user] = lambda: TEST_USER
    # 问答不改数据：记在审计表里（datapoint 名下），不进研究的修改记录（导出的 Change History）
    with Session(engine) as s:
        asked = s.scalars(select(AuditLog).where(AuditLog.action == "ask")).all()
    assert [e.after["question"] for e in asked] == [
        "Is there a result yet?",
        "What is the total?",
    ]
    assert asked[0].entity == "datapoint"
    log = client.get(f"/api/v1/datapoints/{dp}/audit-log").json()
    assert not any(e["action"] == "ask" for e in log)


# ---------- 真实模型偶尔回的不是 JSON（11/3 DeepSeek 实测遇到） ----------


class Flaky:
    """前 bad 次回答不是 JSON，之后按 replies 答。"""

    model = "flaky"

    def __init__(self, bad, *replies):
        self.bad = bad
        self.replies = list(replies)
        self.prompts = []

    def complete_json(self, system, user):
        from app.agent.llm import LLMFormatError

        self.prompts.append(json.loads(user))
        if self.bad > 0:
            self.bad -= 1
            raise LLMFormatError("LLM did not return valid JSON.", "{oops", 30)
        return self.replies.pop(0), 50


def test_one_bad_reply_is_retried(ctx):
    llm = Flaky(1, {"answer": "Fine now."})
    a = ask(ctx.session, ctx.dp, ctx.result, "q", llm)
    assert a.answer == "Fine now." and a.tokens == 80
    assert (
        "not one valid JSON object" in llm.prompts[1]["tool_results_so_far"][0]["error"]
    )


def test_two_bad_replies_in_a_row_give_a_polite_answer(client, engine):
    dp = build(engine)
    use(Flaky(2, {"answer": "never used"}))
    r = post(client, dp)
    assert r.status_code == 200
    assert r.json()["answer"].startswith("Sorry, I could not put an answer together")


def test_the_model_is_told_not_to_show_ids(ctx):
    llm = Script({"answer": "ok"})
    ask(ctx.session, ctx.dp, ctx.result, "q", llm)
    assert "never write ids" in llm.system and "at most four sentences" in llm.system


# ---------- 回答下面的小条形图（数字来自工具，不经过 LLM） ----------


def test_charts_are_drawn_from_tool_results(ctx):
    from app.agent.ask import chart_from

    assert (
        TOOLS["hotspots"].run(ctx, {})["unit"] == "kg CO2-eq per functional unit"
    )  # 模型要看到单位
    hot = chart_from("hotspots", TOOLS["hotspots"].run(ctx, {}))
    # 测试数据里 Operations 占 99.6%：按阶段画没信息，改按类别画
    assert hot["kind"] == "share" and hot["rows"][0]["label"] == "Electricity"
    assert hot["title"].endswith("by category")
    assert hot["rows"][0]["text"].endswith("%")

    top = chart_from("top_activities", TOOLS["top_activities"].run(ctx, {}))
    assert [r["label"] for r in top["rows"]][:2] == ["Electricity", "Diesel"]
    assert (
        top["rows"][0]["value"] == pytest.approx(0.726, abs=1e-3)
        and len(top["rows"]) <= 5
    )

    # 审核进度、数据问题不画；没有可画的数也不画
    assert chart_from("review_status", TOOLS["review_status"].run(ctx, {})) is None
    assert chart_from("assumptions", TOOLS["assumptions"].run(ctx, {})) is None


def test_sensitivity_chart_shows_signed_changes():
    from app.agent.ask import chart_from

    out = {
        "category": "gwp100",
        "activities": [
            {"id": 1, "name": "Waste", "alternatives": [{"factor": "MSW", "change_in_total": "+8.2%"}]},
            {"id": 2, "name": "Bus", "alternatives": [
                {"factor": "Electric bus", "change_in_total": "-0.2%"},
                {"factor": "Tap water", "change_in_total": None},
            ]},
        ],
    }  # fmt: skip
    chart = chart_from("sensitivity", out)
    assert chart["kind"] == "change"
    assert [(r["label"], r["text"]) for r in chart["rows"]] == [
        ("Waste → MSW", "+8.2%"),
        ("Bus → Electric bus", "-0.2%"),
    ]


def test_the_api_returns_the_last_chart_with_original_names(client, engine):
    dp = build(engine)
    elec = electricity_id(engine, dp)
    with Session(engine) as s:  # 原名和脱敏名不同：图上显示原名
        a = s.get(Activity, elec)
        a.raw_name, a.name_scrubbed = (
            "Electricity (ACME office)",
            "Electricity ([COMPANY] office)",
        )
        s.commit()
    use(
        Script(
            {"tool": "hotspots", "args": {}},
            {"tool": "top_activities", "args": {"n": 3}},
            {"tool": "review_status", "args": {}},  # 不画图：仍用上一张
            {"answer": "Electricity is largest.", "activity_ids": [elec]},
        )
    )
    chart = post(client, dp, "Tell me about electricity").json()["chart"]
    assert chart["title"] == "Share of GWP100 · largest activities"  # 代码换成指标名
    assert chart["kind"] == "share"
    assert chart["rows"][0]["label"] == "Electricity (ACME office)"
    assert chart["rows"][0]["activity_id"] == elec


def test_hotspot_chart_switches_to_categories_when_one_stage_dominates():
    from app.agent.ask import chart_from

    out = {
        "category": "gwp100",
        "by_stage": [{"stage": "Organization Level", "share": "100.0%"}, {"stage": "Contract Level", "share": "0.0%"}],
        "tier1_hotspots": [
            {"stage": "Organization Level", "category": "Materials and equipment", "share": "93.3%"},
            {"stage": "Organization Level", "category": "Transport", "share": "5.8%"},
            {"stage": "Organization Level", "category": "Waste", "share": "0.9%"},
        ],
    }  # fmt: skip
    chart = chart_from("hotspots", out)
    assert chart["title"] == "Share of gwp100 by category"
    assert [r["label"] for r in chart["rows"]] == [
        "Materials and equipment",
        "Transport",
        "Waste",
    ]
    # 阶段分得开时仍按阶段画；0.0% 的行不画
    out["by_stage"] = [{"stage": "Operations", "share": "70.0%"}, {"stage": "Preparation", "share": "30.0%"}, {"stage": "End", "share": "0.0%"}]  # fmt: skip
    assert [r["label"] for r in chart_from("hotspots", out)["rows"]] == [
        "Operations",
        "Preparation",
    ]


def test_the_model_gets_category_names(ctx):
    llm = Script({"answer": "ok"})
    ask(ctx.session, ctx.dp, ctx.result, "q", llm)
    assert "gwp100: GWP100" in llm.system and 'codes (like "gwp100")' in llm.system


def test_the_chart_follows_the_question_not_the_route(client, engine):
    """11/3：问热点就画热点图，即使 Agent 后来又查了贡献最大的活动。"""
    dp = build(engine)
    route = [
        {"tool": "hotspots", "args": {}},
        {"tool": "top_activities", "args": {}},
        {"answer": "Operations dominates."},
    ]
    use(Script(*route))
    hot = post(client, dp, "What are the main hotspots?").json()["chart"]
    assert hot["title"].startswith("Share of GWP100 by")  # 热点图（阶段或类别）
    use(Script(*route))
    other = post(client, dp, "Tell me about electricity").json()["chart"]
    assert other["title"].endswith("largest activities")  # 没有指明类型：最后一个能画的
