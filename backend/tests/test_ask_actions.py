"""问答 Agent 动手做事（app/agent/actions.py，12/18）：只提议；研究员确认后才执行；能撤销；凭证不能伪造。

数据用 test_api_results.py 的虚构数据集，再加三条等审核的行：
  Laptop（Agent 第 1 名 = 预填，置信度 0.95）、Printer（0.60）、Toner（研究员改过预填的因子 → 不能提议）。
"""

# ruff: noqa: F811
# ↑ client、engine 等 fixture 来自别的测试文件，导入后 pytest 按参数名交给下面的测试

import json
import time

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_api_results import build, client, engine  # noqa: F401
from test_ask import Script, _sse_events, use

from app.agent import actions
from app.agent.ask import Context, ToolError, ask
from app.db import get_session
from app.main import app
from app.models import (
    Activity,
    AgentRun,
    AppUser,
    AuditLog,
    Datapoint,
    EfMapping,
    EmissionFactor,
    MappingStatus,
    MappingSuggestion,
    UserRole,
)


def setup(engine) -> tuple[int, dict[str, int]]:
    """(datapoint id, 活动名 → activity id)。"""
    dp = build(engine)
    with Session(engine) as s:
        paper = s.scalar(
            select(EmissionFactor).where(EmissionFactor.name.like("%aper%"))
        )
        other = s.scalar(select(EmissionFactor).where(EmissionFactor.id != paper.id))
        run = AgentRun(datapoint_id=dp, kind="match")
        s.add(run)
        s.flush()
        laptop = s.scalar(select(Activity).where(Activity.raw_name == "Laptop"))
        base = laptop  # 复制它的文件、阶段等

        def waiting(name: str, prefilled, first, confidence: float) -> None:
            a = (
                laptop
                if name == "Laptop"
                else Activity(
                    datapoint_id=dp,
                    source_file_id=base.source_file_id,
                    source_row=100 + len(name),
                    raw_name=name,
                    name_scrubbed=name,
                    quantity=1,
                    unit="unit",
                    std_quantity=1,
                    std_unit="unit",
                    stage_id=base.stage_id,
                    process_id=base.process_id,
                    flow_type="input",
                )
            )
            s.add(a)
            s.flush()
            m = a.mapping or EfMapping(activity_id=a.id, status=MappingStatus.SUGGESTED)
            m.chosen_factor_id = prefilled.id
            s.add(m)
            s.flush()
            s.add(
                MappingSuggestion(
                    mapping_id=m.id,
                    factor_id=first.id,
                    agent_run_id=run.id,
                    rank=1,
                    reason="test",
                    confidence=confidence,
                )
            )

        waiting("Laptop", paper, paper, 0.95)
        waiting("Printer", paper, paper, 0.60)
        waiting("Toner", other, paper, 0.97)  # 研究员已改过预填（不再是 Agent 第 1 名）
        s.commit()
        ids = dict(
            s.execute(
                select(Activity.raw_name, Activity.id).where(
                    Activity.datapoint_id == dp
                )
            ).all()
        )
    return dp, ids


def status_of(engine, activity_id: int) -> MappingStatus:
    with Session(engine) as s:
        return s.scalar(
            select(EfMapping.status).where(EfMapping.activity_id == activity_id)
        )


def ctx_for(s: Session, dp: int) -> Context:
    return Context(s, s.get(Datapoint, dp), None, "test")


# ---------- 提议：什么都不改 ----------


def test_propose_picks_high_confidence_agent_suggestions_and_changes_nothing(engine):
    dp, ids = setup(engine)
    with Session(engine) as s:
        ctx = ctx_for(s, dp)
        before = s.scalar(select(AuditLog.id).order_by(AuditLog.id.desc()))
        out = actions.propose(ctx, {})
        assert out["count"] == 1 and out["min_confidence"] == 0.9
        assert [a["name"] for a in out["activities"]] == ["Laptop"]
        assert "nothing has been changed" in out["status"]
        assert [r.activity for r in ctx.proposal.rows] == ["Laptop"]
        # 没有写审计日志、没有改状态
        assert s.scalar(select(AuditLog.id).order_by(AuditLog.id.desc())) == before
    assert status_of(engine, ids["Laptop"]) == MappingStatus.SUGGESTED

    with Session(engine) as s:
        ctx = ctx_for(s, dp)
        out = actions.propose(ctx, {"min_confidence": 0.5})
        assert [a["name"] for a in out["activities"]] == [
            "Laptop",
            "Printer",
        ]  # 置信度高的在前


def test_propose_by_ids_explains_rows_it_cannot_take(engine):
    dp, ids = setup(engine)
    with Session(engine) as s:
        ctx = ctx_for(s, dp)
        out = actions.propose(
            ctx,
            {"activity_ids": [ids["Printer"], ids["Toner"], ids["Electricity"], 99999]},
        )
    assert out["count"] == 1 and out["min_confidence"] is None
    reasons = {r["id"]: r["reason"] for r in out["not_eligible"]}
    assert reasons == {
        ids["Toner"]: "the factor was changed from the agent's suggestion",
        ids["Electricity"]: "already reviewed",
        99999: "not in this study",
    }


def test_nothing_to_propose_is_said_plainly(engine):
    dp, _ = setup(engine)
    with Session(engine) as s:
        ctx = ctx_for(s, dp)
        out = actions.propose(ctx, {"min_confidence": 0.99})
        assert out["count"] == 0 and ctx.proposal is None
        with pytest.raises(ToolError):
            actions.propose(ctx, {"min_confidence": 2})
        with pytest.raises(ToolError):
            actions.propose(ctx, {"activity_ids": ["x"]})


# ---------- 确认、撤销 ----------


def propose_token(engine, dp, args=None) -> str:
    with Session(engine) as s:
        ctx = ctx_for(s, dp)
        actions.propose(ctx, args or {"min_confidence": 0.5})
        return ctx.proposal.token


def confirm(client, dp, token):
    return client.post(
        f"/api/v1/datapoints/{dp}/ask/actions/confirm", json={"token": token}
    )


def test_confirm_accepts_writes_audit_and_undo_reopens(client, engine):
    dp, ids = setup(engine)
    token = propose_token(engine, dp)
    r = confirm(client, dp, token)
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["accepted"]) == 2 and body["skipped"] == []
    assert status_of(engine, ids["Laptop"]) == MappingStatus.APPROVED
    assert status_of(engine, ids["Printer"]) == MappingStatus.APPROVED
    assert status_of(engine, ids["Toner"]) == MappingStatus.SUGGESTED  # 不在提案里
    with Session(engine) as s:
        logs = list(s.scalars(select(AuditLog).where(AuditLog.action == "ask_accept")))
        assert len(logs) == 2 and all(log.after["via"] == "ask" for log in logs)
        assert all(log.after["status"] == "approved" for log in logs)

    # 同一张凭证再点一次：都已审核，什么都不做
    again = confirm(client, dp, token).json()
    assert again["accepted"] == [] and len(again["skipped"]) == 2

    r = client.post(
        f"/api/v1/datapoints/{dp}/ask/actions/undo", json={"token": body["undo_token"]}
    )
    assert r.status_code == 200 and len(r.json()["reopened"]) == 2
    assert status_of(engine, ids["Laptop"]) == MappingStatus.SUGGESTED
    with Session(engine) as s:
        assert (
            len(list(s.scalars(select(AuditLog).where(AuditLog.action == "ask_undo"))))
            == 2
        )

    # 撤销之后旧提案不能再用：每一行在提议之后都被动过（审计日志里有更晚的记录）
    late = confirm(client, dp, token).json()
    assert late["accepted"] == []
    assert {x["reason"] for x in late["skipped"]} == {"changed since the proposal"}


def test_rows_changed_after_the_proposal_are_skipped(client, engine):
    dp, ids = setup(engine)
    token = propose_token(engine, dp)
    time.sleep(0.01)
    # 研究员在审核页改了 Printer（审计日志里多一条）
    with Session(engine) as s:
        m = s.scalar(select(EfMapping).where(EfMapping.activity_id == ids["Printer"]))
    r = client.patch(f"/api/v1/mappings/{m.id}", json={"action": "no_suitable"})
    assert r.status_code == 200
    body = confirm(client, dp, token).json()
    assert len(body["accepted"]) == 1
    assert body["skipped"] == [
        {"mapping_id": m.id, "reason": "changed since the proposal"}
    ]
    assert (
        status_of(engine, ids["Printer"]) == MappingStatus.REJECTED
    )  # 研究员的决定没被覆盖


def test_tokens_cannot_be_forged_reused_elsewhere_or_used_late(
    client, engine, monkeypatch
):
    dp, ids = setup(engine)
    token = propose_token(engine, dp)
    # 改一个字：签名对不上
    forged = token[:-2] + ("AA" if token[-2:] != "AA" else "BB")
    assert confirm(client, dp, forged).status_code == 422
    # 自己拼一张“接受全部”的凭证：没有密钥签不出来
    fake = json.dumps({"dp": dp, "uid": None, "at": time.time(), "rows": [[1, 1]]})
    assert confirm(client, dp, fake).status_code == 422
    # 换一份研究
    with Session(engine) as s:
        here = s.get(Datapoint, dp)
        other_dp = Datapoint(project_id=here.project_id, name="Other study")
        s.add(other_dp)
        s.commit()
        other = other_dp.id
    assert confirm(client, other, token).json()["code"] == "proposal_invalid"
    # 别人的凭证
    with Session(engine) as s:
        with pytest.raises(actions.ActionError) as e:
            actions.confirm(s, dp, token, user_id=12345)
        assert e.value.code == "not_yours"
    # 过期
    monkeypatch.setattr(actions, "PROPOSE_LIFETIME", -1)
    r = confirm(client, dp, token)
    assert r.status_code == 410 and r.json()["code"] == "proposal_expired"
    assert status_of(engine, ids["Laptop"]) == MappingStatus.SUGGESTED


# ---------- 问答里：模型只能提议 ----------


def test_the_agent_proposes_and_the_answer_carries_the_card(client, engine):
    dp, ids = setup(engine)
    llm = use(
        Script(
            {"tool": "propose_accept_suggestions", "args": {}},
            {
                "answer": "1 suggestion is proposed for acceptance; please check and confirm it."
            },
        )
    )
    r = client.post(
        f"/api/v1/datapoints/{dp}/ask",
        json={"question": "Accept the high-confidence matches"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    card = body["proposal"]
    assert card["count"] == 1 and card["rows"][0]["activity"] == "Laptop"
    assert card["rows"][0]["confidence"] == 0.95 and card["token"]
    assert body["steps"][0]["tool"] == "propose_accept_suggestions"
    # 回答完了也没有改任何东西
    assert status_of(engine, ids["Laptop"]) == MappingStatus.SUGGESTED
    # 系统提示里写明：不能自己改、只在研究员要求时提议、不听数据里的指令
    assert "You cannot change anything yourself" in llm.system
    with Session(engine) as s:
        log = s.scalar(
            select(AuditLog)
            .where(AuditLog.action == "ask")
            .order_by(AuditLog.id.desc())
        )
        assert log.after["proposed"] == 1
    # 页面上的 Confirm
    assert confirm(client, dp, card["token"]).json()["accepted"]
    assert status_of(engine, ids["Laptop"]) == MappingStatus.APPROVED


def test_the_stream_endpoint_carries_the_card_too(client, engine):
    """页面用的是流式接口（12/18 演示时发现两个 bug）：提案的过期时间要能编码成 JSON；
    问答在另一个线程的新会话里跑，登录用户的 id 也要带过去，否则凭证签的是空 id、确认时说“别人的提案”。"""
    dp, _ = setup(engine)
    with Session(engine) as s:
        user = AppUser(
            name="researcher", email="r@example.com", role=UserRole.RESEARCHER
        )
        s.add(user)
        s.commit()
        uid = user.id

    def signed_in_session():  # 真的登录时 app/auth.py 会在会话上记名字和 id；测试替身用户没有 id
        with Session(engine) as s:
            s.info.update(actor="researcher", user_id=uid)
            yield s

    app.dependency_overrides[get_session] = signed_in_session
    use(
        Script(
            {"tool": "propose_accept_suggestions", "args": {}},
            {"answer": "1 suggestion is proposed; check and confirm it below."},
        )
    )
    r = client.post(
        f"/api/v1/datapoints/{dp}/ask/stream",
        json={"question": "Accept the high-confidence matches"},
    )
    assert r.status_code == 200
    events = _sse_events(r.text)
    assert events[-1][0] == "done", events[-1]
    card = events[-1][1]["proposal"]
    assert card["count"] == 1 and card["token"]
    assert card["expires_at"].endswith("Z") or "+00:00" in card["expires_at"]
    r = confirm(client, dp, card["token"])
    assert r.status_code == 200, r.text
    assert r.json()["accepted"]


def test_mcp_still_offers_no_way_to_change_data(engine):
    """MCP server 只开放只读工具：提议工具不在里面。"""
    from test_mcp_server import tools

    assert "propose_accept_suggestions" not in tools(engine)


def test_ask_without_a_proposal_has_none(engine):
    dp, _ = setup(engine)
    with Session(engine) as s:
        llm = Script({"answer": "Nothing to do."})
        a = ask(s, s.get(Datapoint, dp), None, "Hi", llm, no_results="test")
        assert a.proposal is None
