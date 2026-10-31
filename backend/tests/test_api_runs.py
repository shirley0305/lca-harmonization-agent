"""测试 Agent 运行接口：启动（后台）→ 查进度 → 活动带上类别；手动改类别。用 FakeLLM，不联网。"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from test_api_inventory import new_datapoint, upload

from app.agent.graph import UNCLASSIFIED
from app.agent.llm import FakeLLM, LLMError
from app.agent.runner import fail_interrupted_runs
from app.api.runs import get_llm_factory, get_session_factory
from app.db import Base, get_session, make_engine
from app.main import app
from app.models import AgentRun, Datapoint, Project, QualityFlag, RunStatus


def answer_all(system, user, tier1="Materials and equipment", scope="service"):
    import json

    rows = json.loads(user)["activities"]
    return {
        "results": [
            {"id": a["id"], "tier1": tier1, "scope": scope, "flow_type": "input"}
            for a in rows
        ]
    }


@pytest.fixture
def engine():
    engine = make_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def llm_box():
    """测试里可以换掉要用的 LLM：llm_box["make"] = lambda: FakeLLM(...)"""
    return {"make": lambda: FakeLLM(answer_all)}


@pytest.fixture
def client(engine, llm_box):
    factory = sessionmaker(bind=engine)

    def session_for_tests():
        with factory() as s:
            yield s

    app.dependency_overrides[get_session] = session_for_tests
    app.dependency_overrides[get_session_factory] = lambda: factory
    app.dependency_overrides[get_llm_factory] = lambda: lambda: llm_box["make"]()
    yield TestClient(app)  # 不用 with：不触发启动时的 lifespan（它连的是真实数据库）
    app.dependency_overrides.clear()


def start(client, dp):
    return client.post(f"/api/v1/datapoints/{dp}/runs", json={"kind": "classify"})


def test_a_run_classifies_activities_in_the_background(client):
    dp = new_datapoint(client)
    upload(client, dp)
    r = start(client, dp)
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "queued"
    # TestClient 在返回响应后就把后台任务跑完了
    run = client.get(f"/api/v1/runs/{r.json()['id']}").json()
    assert run["status"] == "succeeded"
    assert run["total"] == run["processed"] > 0
    assert run["model"] == "fake" and run["tokens"] == 100 and run["error"] is None
    acts = client.get(f"/api/v1/datapoints/{dp}/activities").json()
    assert {a["category"] for a in acts} == {
        "Materials and equipment (Service related)"
    }
    assert client.get(f"/api/v1/datapoints/{dp}/runs/latest").json()["id"] == run["id"]


def test_latest_run_is_null_before_any_run(client):
    dp = new_datapoint(client)
    r = client.get(f"/api/v1/datapoints/{dp}/runs/latest")
    assert r.status_code == 200 and r.json() is None


def test_cannot_run_without_activities_or_datapoint(client):
    dp = new_datapoint(client)
    assert start(client, dp).json()["code"] == "no_activities"
    assert start(client, 999).status_code == 404


def test_cannot_start_a_second_run_while_one_is_active(client, engine):
    dp = new_datapoint(client)
    upload(client, dp)
    with Session(engine) as s:
        s.add(AgentRun(datapoint_id=dp, status=RunStatus.RUNNING))
        s.commit()
    r = start(client, dp)
    assert r.status_code == 409 and r.json()["code"] == "run_in_progress"


def test_missing_llm_settings_give_a_clear_error(client, llm_box):
    dp = new_datapoint(client)
    upload(client, dp)

    def not_configured():
        raise LLMError("LLM is not configured: set LLM_API_KEY in .env.")

    llm_box["make"] = not_configured
    r = start(client, dp)
    assert r.status_code == 503 and r.json()["code"] == "llm_not_configured"
    assert "LLM_API_KEY" in r.json()["message"]


def test_an_unexpected_error_marks_the_run_failed_and_saves_nothing(client, llm_box):
    dp = new_datapoint(client)
    upload(client, dp)

    def crash(system, user):
        raise RuntimeError("boom")

    llm_box["make"] = lambda: FakeLLM(crash)
    run_id = start(client, dp).json()["id"]
    run = client.get(f"/api/v1/runs/{run_id}").json()
    assert run["status"] == "failed" and "boom" in run["error"]
    acts = client.get(f"/api/v1/datapoints/{dp}/activities").json()
    assert {a["category"] for a in acts} == {None}


def test_categories_can_be_listed_and_set_by_hand(client, engine, llm_box):
    cats = client.get("/api/v1/categories").json()
    assert len(cats) == 9 and "Transport (Employee Commute)" in cats

    dp = new_datapoint(client)
    upload(client, dp)
    llm_box["make"] = lambda: FakeLLM(lambda s, u: {})  # 什么都分不出来 → 全部加标记
    start(client, dp)
    act = client.get(f"/api/v1/datapoints/{dp}/activities").json()[0]
    with Session(engine) as s:
        assert (
            s.scalars(select(QualityFlag).where(QualityFlag.activity_id == act["id"]))
            .one()
            .type
            == UNCLASSIFIED
        )

    r = client.patch(
        f"/api/v1/activities/{act['id']}", json={"category": "Waste (Office)"}
    )
    assert r.status_code == 200 and r.json()["category"] == "Waste (Office)"
    with Session(engine) as s:  # 改了就不再标“分不出来”
        assert (
            s.scalars(
                select(QualityFlag).where(QualityFlag.activity_id == act["id"])
            ).all()
            == []
        )

    bad = client.patch(
        f"/api/v1/activities/{act['id']}", json={"category": "Energy (Office)"}
    )
    assert bad.status_code == 422 and bad.json()["code"] == "unknown_category"
    assert (
        client.patch("/api/v1/activities/999", json={"category": None}).status_code
        == 404
    )


def test_runs_left_running_by_a_restart_are_marked_failed(engine):
    with Session(engine) as s:
        dp = Datapoint(project=Project(name="P"), name="D")
        s.add(dp)
        s.flush()
        s.add(AgentRun(datapoint_id=dp.id, status=RunStatus.RUNNING))
        s.commit()
        fail_interrupted_runs(s)
        run = s.scalars(select(AgentRun)).one()
        assert run.status == RunStatus.FAILED and "restarted" in run.error


def test_run_times_are_returned_as_utc(client):
    # SQLite 读回来没有时区；不带 Z 的话浏览器会当成本地时间，新加坡就早 8 小时
    dp = new_datapoint(client)
    upload(client, dp)
    run = client.get(f"/api/v1/runs/{start(client, dp).json()['id']}").json()
    assert run["started_at"].endswith("Z") and run["finished_at"].endswith("Z")
