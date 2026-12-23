"""报告草稿的接口（12/21）：开始 → 等确认大纲 → 写完 → 导出 Word；出错后继续；审核人不能起草。"""

import io
from types import SimpleNamespace

import pytest
from docx import Document
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy.orm import Session
from test_api_results import build, client, engine  # noqa: F401
from test_report import fake

from app.agent.llm import LLMError
from app.api.report import get_checkpointer
from app.api.runs import get_llm_factory, get_session_factory
from app.auth import current_user
from app.main import app
from app.models import Datapoint, Project, UserRole


@pytest.fixture
def setup(engine, client):  # noqa: F811
    """内存 checkpoint + 假 LLM + 测试数据库；返回 (client, datapoint id, 换 LLM 的函数)。"""
    saver = InMemorySaver()
    holder = {"llm": fake()}
    app.dependency_overrides[get_checkpointer] = lambda: saver
    app.dependency_overrides[get_llm_factory] = lambda: lambda: holder["llm"]
    app.dependency_overrides[get_session_factory] = lambda: lambda: Session(engine)
    dp = build(engine)
    yield client, dp, holder
    for dep in (get_checkpointer, get_llm_factory, get_session_factory):
        app.dependency_overrides.pop(dep, None)


def url(dp, tail=""):
    return f"/api/v1/datapoints/{dp}/report{tail}"


def test_draft_review_write_and_export(setup):
    api, dp, _ = setup
    assert api.get(url(dp)).json()["status"] == "none"
    r = api.post(url(dp))
    assert r.status_code == 202
    s = api.get(url(dp)).json()
    assert s["status"] == "review" and len(s["outline"]) == 2
    assert {x["name"] for x in s["sources"]} >= {"hotspots", "completeness"}

    outline = [
        {
            "title": "Key results",
            "brief": "Totals.",
            "sources": ["hotspots", "top_activities"],
        }
    ]
    r = api.put(url(dp, "/outline"), json={"sections": outline})
    assert r.status_code == 202
    s = api.get(url(dp)).json()
    assert s["status"] == "done"
    assert [x["title"] for x in s["sections"]] == ["Key results"]

    r = api.get(url(dp, "/export"))
    assert r.status_code == 200
    assert "lca_report.docx" in r.headers["content-disposition"]
    text = "\n".join(p.text for p in Document(io.BytesIO(r.content)).paragraphs)
    assert "1 Key results" in text and s["sections"][0]["text"].split("\n")[0] in text


def test_cannot_start_twice_until_discarded(setup):
    api, dp, _ = setup
    api.post(url(dp))
    assert api.post(url(dp)).json()["code"] == "report_exists"
    assert api.delete(url(dp)).json()["status"] == "none"
    assert api.post(url(dp)).status_code == 202


def test_outline_rules(setup):
    api, dp, _ = setup
    assert (
        api.put(url(dp, "/outline"), json={"sections": [{"title": "A"}]}).json()["code"]
        == "not_waiting"
    )
    api.post(url(dp))
    r = api.put(url(dp, "/outline"), json={"sections": []})
    assert r.status_code == 422 and r.json()["code"] == "invalid_outline"
    assert api.get(url(dp, "/export")).json()["code"] == "not_done"


def test_redraft_one_section(setup):
    api, dp, holder = setup
    api.post(url(dp))
    api.put(url(dp, "/outline"), json={"sections": api.get(url(dp)).json()["outline"]})
    holder["llm"] = fake(write=lambda title, user: {"paragraphs": ["Rewritten."]})
    assert api.post(url(dp, "/sections/1/redraft")).status_code == 202
    sections = api.get(url(dp)).json()["sections"]
    assert sections[1]["text"] == "Rewritten." and sections[0]["text"] != "Rewritten."
    assert (
        api.post(url(dp, "/sections/9/redraft")).json()["code"] == "section_not_found"
    )


def test_redraft_with_a_request_from_the_researcher(setup, engine):  # noqa: F811
    # 12/23：重写时可以写一句要求；writer 收到它（规则照旧），审计日志记下
    from app.models import AuditLog

    api, dp, holder = setup
    api.post(url(dp))
    api.put(url(dp, "/outline"), json={"sections": api.get(url(dp)).json()["outline"]})
    seen = []

    def write(title, user):
        seen.append(user)
        return {"paragraphs": ["Short."]}

    holder["llm"] = fake(write=write)
    r = api.post(
        url(dp, "/sections/0/redraft"),
        json={"instruction": "  Shorter, lead with electricity "},
    )
    assert r.status_code == 202
    assert "REQUEST FROM THE RESEARCHER" in seen[0] and seen[0].endswith(
        "Shorter, lead with electricity"
    )
    with Session(engine) as s:
        log = s.query(AuditLog).filter_by(action="redraft_section").one()
        assert log.after["request"] == "Shorter, lead with electricity"
    too_long = api.post(url(dp, "/sections/0/redraft"), json={"instruction": "x" * 301})
    assert too_long.status_code == 422


def test_a_crash_while_writing_can_be_continued(setup):
    # 后台写到一半出了不是 LLM 的错（像进程被杀）：checkpoint 留着，状态 stopped，可以继续
    api, dp, holder = setup
    api.post(url(dp))
    outline = api.get(url(dp)).json()["outline"]

    def crash(title, user):
        raise RuntimeError("server stopped")

    holder["llm"] = fake(write=crash)
    api.put(url(dp, "/outline"), json={"sections": outline})
    s = api.get(url(dp)).json()
    assert s["status"] == "stopped" and s["error"] == "server stopped"

    holder["llm"] = fake()
    assert api.post(url(dp, "/continue")).status_code == 202
    s = api.get(url(dp)).json()
    assert s["status"] == "done" and s["error"] is None and len(s["sections"]) == 2


def test_needs_results_and_a_configured_llm(setup, engine):  # noqa: F811
    api, dp, _ = setup
    with Session(engine) as s:
        empty = Datapoint(project=Project(name="Q"), name="empty")
        s.add(empty)
        s.commit()
        empty_id = empty.id
    assert api.post(url(empty_id)).json()["code"] == "no_activities"
    assert api.get(url(999)).status_code == 404

    def broken():
        raise LLMError("LLM_API_KEY is not set.")

    app.dependency_overrides[get_llm_factory] = lambda: broken
    r = api.post(url(dp))
    assert r.status_code == 503 and r.json()["code"] == "llm_not_configured"


def test_reviewers_cannot_draft(setup):
    api, dp, _ = setup
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(
        id=None,
        name="r",
        email="r@example.com",
        role=UserRole.REVIEWER,
        must_change_password=False,
    )
    assert api.post(url(dp)).status_code == 403
    assert api.get(url(dp)).status_code == 200  # 看可以
