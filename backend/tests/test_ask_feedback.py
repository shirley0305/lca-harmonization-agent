"""测试问答回答的 👍 / 👎 进测试集（12/25）：评价 → 列表 → 进测试集 / 忽略 / 放回；评估脚本读出这些题。"""

# ruff: noqa: F811

import importlib.util
from pathlib import Path

from conftest import TEST_USER
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_api_results import build, client, engine  # noqa: F401

from app.auth import current_user
from app.main import app
from app.models import AskFeedback, AuditLog, Datapoint, UserRole
from app.study_delete import delete_datapoint

DOWN = {
    "question": "How much would we save with 20% less electricity?",
    "answer": "About 135 t CO2e.",
    "tools": ["hotspots", "not_a_tool"],
    "activity_ids": [1],
    "rating": "down",
    "reason": "wrong_number",
    "comment": " should use what_if ",
}


def rate(client, dp, body=DOWN):
    r = client.post(f"/api/v1/datapoints/{dp}/ask/feedback", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_rating_is_saved_with_the_answer(client, engine):
    dp = build(engine)
    f = rate(client, dp)
    assert f["status"] == "new" and f["rating"] == "down"
    assert f["tools"] == ["hotspots"]  # 不认识的工具名不存
    assert f["comment"] == "should use what_if"
    assert f["created_by"] == "researcher" and f["study"] == "P / D1"
    up = rate(client, dp, {**DOWN, "rating": "up", "reason": "wrong_number"})
    assert up["reason"] is None  # 👍 没有“哪里错了”
    listed = client.get("/api/v1/ask-feedback").json()
    assert listed["counts"] == {
        "new": 2,
        "added": 0,
        "dismissed": 0,
        "up": 1,
        "down": 1,
    }
    assert "what_if" in listed["tools"]
    assert [i["id"] for i in listed["items"]] == [up["id"], f["id"]]  # 新的在前


def test_add_dismiss_reopen_with_audit(client, engine):
    dp = build(engine)
    f = rate(client, dp)
    r = client.post(
        f"/api/v1/ask-feedback/{f['id']}/add",
        json={
            "question": "If we used 20% less electricity, how much would the total fall?",
            "expected_tools": ["what_if"],
            "expected_numbers": [0.1009],
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "added" and r.json()["expected_tools"] == ["what_if"]
    assert r.json()["question"].startswith("If we used")
    assert (
        client.get("/api/v1/ask-feedback?status=added").json()["items"][0]["id"]
        == f["id"]
    )
    assert (
        client.post(f"/api/v1/ask-feedback/{f['id']}/dismiss").json()["status"]
        == "dismissed"
    )
    assert (
        client.post(f"/api/v1/ask-feedback/{f['id']}/reopen").json()["status"] == "new"
    )
    with Session(engine) as s:
        actions = s.scalars(
            select(AuditLog.action).where(AuditLog.entity == "ask_feedback")
        ).all()
    assert actions == ["added", "dismissed", "new"]


def test_unknown_tools_and_missing_items_are_refused(client, engine):
    dp = build(engine)
    f = rate(client, dp)
    r = client.post(
        f"/api/v1/ask-feedback/{f['id']}/add",
        json={"question": "q", "expected_tools": ["nope"]},
    )
    assert r.status_code == 422 and r.json()["code"] == "unknown_tool"
    assert client.post("/api/v1/ask-feedback/999/dismiss").status_code == 404
    assert (
        client.post("/api/v1/datapoints/999/ask/feedback", json=DOWN).status_code == 404
    )


def test_reviewers_can_rate_but_not_add(client, engine):
    dp = build(engine)
    reviewer = type(TEST_USER)(**{**vars(TEST_USER), "role": UserRole.REVIEWER})
    app.dependency_overrides[current_user] = lambda: reviewer
    f = rate(client, dp)
    assert (
        client.post(
            f"/api/v1/ask-feedback/{f['id']}/add", json={"question": "q"}
        ).status_code
        == 403
    )


def test_evaluation_script_runs_added_questions_and_study_delete_removes_them(
    client, engine
):
    dp = build(engine)
    added = rate(client, dp)
    rate(client, dp)  # 还没审核：不跑
    client.post(
        f"/api/v1/ask-feedback/{added['id']}/add",
        json={
            "question": "Q?",
            "expected_tools": ["what_if"],
            "expected_numbers": [1.5],
        },
    )
    path = Path(__file__).resolve().parents[2] / "scripts" / "evaluate_ask.py"
    spec = importlib.util.spec_from_file_location("evaluate_ask_for_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with Session(engine) as s:
        cases = module.feedback_cases(s, s.get(Datapoint, dp))
        assert [(c.id, c.question, c.tools) for c in cases] == [
            (f"feedback_{added['id']}", "Q?", {"what_if"})
        ]
        assert cases[0].expect(None).numbers == [1.5]
        delete_datapoint(s, s.get(Datapoint, dp))
        s.commit()
        assert s.scalars(select(AskFeedback)).all() == []
