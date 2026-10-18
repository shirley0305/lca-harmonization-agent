"""测试因子匹配的接口：启动匹配（后台）→ 读每条活动的建议。样例因子库 + FakeLLM，不联网。"""

import json
import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from test_api_inventory import new_datapoint, upload
from test_factor_import import FILES

from app.agent import retrieve
from app.agent.llm import FakeLLM
from app.agent.match import EXPAND_PROMPT
from app.api.runs import get_llm_factory, get_session_factory
from app.db import Base, get_session, make_engine
from app.factor_import import import_factors
from app.main import app


def pick_first(system, user):
    """查询扩展不给关键词；排序选第 1 个候选。"""
    if system == EXPAND_PROMPT:
        return {
            "results": [
                {"id": a["id"], "queries": []} for a in json.loads(user)["activities"]
            ]
        }
    assert re.search(r"^C01 \|", user, flags=re.MULTILINE)
    return {
        "candidates": [
            {"rank": 1, "id": "C01", "reason": "best fit", "confidence": 0.8}
        ]
    }


@pytest.fixture
def client():
    engine = make_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        import_factors(s, **FILES)
        s.commit()
    retrieve._cache.clear()
    factory = sessionmaker(bind=engine)

    def session_for_tests():
        with factory() as s:
            yield s

    app.dependency_overrides[get_session] = session_for_tests
    app.dependency_overrides[get_session_factory] = lambda: factory
    app.dependency_overrides[get_llm_factory] = lambda: lambda: FakeLLM(pick_first)
    yield TestClient(app)
    app.dependency_overrides.clear()
    engine.dispose()


def test_matching_runs_in_the_background_and_mappings_show_the_suggestions(client):
    dp = new_datapoint(client)
    upload(client, dp)  # Laptop（两个阶段）、Electricity (laptop)、Waste (laptop)
    r = client.post(f"/api/v1/datapoints/{dp}/runs", json={"kind": "match"})
    assert r.status_code == 202, r.text
    run = client.get(f"/api/v1/runs/{r.json()['id']}").json()
    assert run["kind"] == "match" and run["status"] == "succeeded"

    acts = {
        a["id"]: a["name"]
        for a in client.get(f"/api/v1/datapoints/{dp}/activities").json()
    }
    mappings = {
        m["activity_id"]: m
        for m in client.get(f"/api/v1/datapoints/{dp}/mappings").json()
    }
    assert set(mappings) == set(acts)  # 每条活动都有一行
    electricity = next(
        m for a, m in mappings.items() if acts[a] == "Electricity (laptop)"
    )
    assert electricity["status"] == "suggested"
    assert electricity["chosen"]["unit"] == "kWh"
    assert [s["rank"] for s in electricity["suggestions"]] == [1]
    assert electricity["suggestions"][0]["reason"] == "best fit"
    assert electricity["chosen"] == electricity["suggestions"][0]["factor"]
    # 样例因子库里没有笔记本电脑：检索不到候选 → 没有合适因子（不用问 LLM）
    laptop = [m for a, m in mappings.items() if acts[a] == "Laptop"]
    assert all(m["no_suitable_factor"] and m["chosen"] is None for m in laptop)


def test_only_the_latest_run_is_shown_and_latest_can_filter_by_kind(client):
    dp = new_datapoint(client)
    upload(client, dp)
    client.post(f"/api/v1/datapoints/{dp}/runs", json={"kind": "match"})
    client.post(f"/api/v1/datapoints/{dp}/runs", json={"kind": "classify"})
    second = client.post(f"/api/v1/datapoints/{dp}/runs", json={"kind": "match"}).json()
    for m in client.get(f"/api/v1/datapoints/{dp}/mappings").json():
        assert len(m["suggestions"]) <= 1  # 不会把两次运行的建议混在一起
    latest_match = client.get(f"/api/v1/datapoints/{dp}/runs/latest?kind=match").json()
    assert latest_match["id"] == second["id"]
    assert (
        client.get(f"/api/v1/datapoints/{dp}/runs/latest?kind=classify").json()["kind"]
        == "classify"
    )


def test_mappings_of_unknown_datapoint_is_404_and_empty_before_matching(client):
    assert client.get("/api/v1/datapoints/999/mappings").status_code == 404
    dp = new_datapoint(client)
    assert client.get(f"/api/v1/datapoints/{dp}/mappings").json() == []


def test_unknown_run_kind_is_rejected(client):
    dp = new_datapoint(client)
    upload(client, dp)
    r = client.post(f"/api/v1/datapoints/{dp}/runs", json={"kind": "dance"})
    assert r.status_code == 422


def test_a_run_can_be_limited_to_the_missing_results(client):
    dp = new_datapoint(client)
    upload(client, dp)
    client.post(f"/api/v1/datapoints/{dp}/runs", json={"kind": "match"})
    r = client.post(
        f"/api/v1/datapoints/{dp}/runs", json={"kind": "match", "scope": "missing"}
    )
    assert r.status_code == 202, r.text
    run = client.get(f"/api/v1/runs/{r.json()['id']}").json()
    assert (
        run["status"] == "succeeded" and run["total"] == 0
    )  # 全都有结果了，什么都不用问
    bad = client.post(
        f"/api/v1/datapoints/{dp}/runs", json={"kind": "match", "scope": "some"}
    )
    assert bad.status_code == 422
