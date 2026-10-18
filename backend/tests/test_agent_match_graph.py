"""测试因子匹配流水线（LangGraph）：用样例因子库 + FakeLLM，不联网。"""

import json
import re

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_factor_import import FILES

from app.agent import retrieve
from app.agent.llm import FakeLLM, LLMError
from app.agent.match import EXPAND_PROMPT
from app.agent.match_graph import NO_SUGGESTION, run_matching
from app.db import Base, make_engine
from app.factor_import import import_factors
from app.models import (
    Activity,
    AgentRun,
    Datapoint,
    EfMapping,
    EmissionFactor,
    MappingStatus,
    MappingSuggestion,
    Project,
    QualityFlag,
    RunStatus,
)


@pytest.fixture
def session():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        import_factors(s, **FILES)
        s.commit()
        retrieve._cache.clear()
        yield s
    engine.dispose()


def add_datapoint(session, activities):
    """activities：(名字, 单位)"""
    dp = Datapoint(project=Project(name="P"), name="D")
    session.add(dp)
    session.flush()
    for name, unit in activities:
        session.add(
            Activity(
                datapoint_id=dp.id,
                raw_name=name,
                name_scrubbed=name,
                unit=unit,
                std_unit=unit,
                flow_type="input",
            )
        )
    session.flush()
    return dp.id


def pick_first(system, user):
    """查询扩展：每条给一个关键词；排序：挑候选里的前两个（C01、C02）。"""
    if system == EXPAND_PROMPT:
        rows = json.loads(user)["activities"]
        return {
            "results": [{"id": a["id"], "queries": ["grid electricity"]} for a in rows]
        }
    n = len(re.findall(r"^C\d+ \|", user, flags=re.MULTILINE))
    return {
        "candidates": [
            {
                "rank": r,
                "id": f"C{r:02d}",
                "reason": f"pick {r}",
                "confidence": 0.9 - r / 10,
            }
            for r in range(1, min(n, 2) + 1)
        ]
    }


def rank_calls(llm):
    return [u for s, u in llm.calls if s != EXPAND_PROMPT]


def test_suggestions_are_saved_with_the_first_pick_prefilled(session):
    dp = add_datapoint(
        session, [("Electricity (laptop)", "kWh"), ("Electricity (laptop)", "kWh")]
    )
    llm = FakeLLM(pick_first)
    progress = []
    result = run_matching(
        session, dp, llm, on_progress=lambda d, t: progress.append((d, t))
    )

    assert len(rank_calls(llm)) == 1  # 两条一样的活动只问一次
    assert (result.activities, result.suggested, result.no_suggestion) == (2, 2, 0)
    assert progress == [(1, 1)]
    for mapping in session.scalars(select(EfMapping)):
        assert mapping.status == MappingStatus.SUGGESTED
        suggestions = mapping.suggestions
        assert [s.rank for s in suggestions] == [1, 2]
        assert mapping.chosen_factor_id == suggestions[0].factor_id
        assert suggestions[0].agent_run_id == result.run_id
    run = session.get(AgentRun, result.run_id)
    assert run.kind == "match" and run.status == RunStatus.SUCCEEDED and run.tokens > 0


def test_no_suitable_factor_is_recorded_without_suggestions(session):
    dp = add_datapoint(session, [("UVC disinfection lamp", "unit")])
    answer = {"candidates": [], "no_suitable_factor": True, "reason": "No lamp"}
    result = run_matching(
        session,
        dp,
        FakeLLM(lambda s, u: {"results": []} if s == EXPAND_PROMPT else answer),
    )
    mapping = session.scalars(select(EfMapping)).one()
    assert mapping.no_suitable_factor and mapping.chosen_factor_id is None
    assert mapping.suggestions == []
    assert result.no_suitable == 1


def test_bad_answers_are_retried_once_then_flagged_and_can_be_run_again(session):
    dp = add_datapoint(session, [("Electricity (laptop)", "kWh")])
    invented = {"candidates": [{"rank": 1, "id": "C99", "confidence": 0.9}]}
    llm = FakeLLM(lambda s, u: {"results": []} if s == EXPAND_PROMPT else invented)
    result = run_matching(session, dp, llm)
    assert len(rank_calls(llm)) == 2  # 第一次 + 重试一次
    assert result.no_suggestion == 1
    assert [f.type for f in session.scalars(select(QualityFlag))] == [NO_SUGGESTION]

    run_matching(session, dp, FakeLLM(pick_first))  # 再运行一次：这次成功，标记清掉
    assert session.scalars(select(QualityFlag)).all() == []
    assert session.scalars(select(EfMapping)).one().chosen_factor_id is not None


def test_llm_failures_mean_no_suggestion_not_a_wrong_answer(session):
    dp = add_datapoint(session, [("Electricity (laptop)", "kWh")])

    def broken(system, user):
        raise LLMError("LLM request failed: 429")

    result = run_matching(session, dp, FakeLLM(broken))
    assert result.no_suggestion == 1 and result.suggested == 0
    assert "query expansion: LLM request failed: 429" in result.errors
    assert session.get(AgentRun, result.run_id).error.startswith("query expansion")


def test_reviewed_activities_are_left_alone(session):
    dp = add_datapoint(session, [("Electricity (laptop)", "kWh"), ("Tap water", "kg")])
    acts = session.scalars(select(Activity).order_by(Activity.id)).all()
    factor = session.scalars(select(EmissionFactor)).first()
    session.add(
        EfMapping(
            activity_id=acts[0].id,
            status=MappingStatus.APPROVED,
            chosen_factor_id=factor.id,
        )
    )
    session.flush()
    llm = FakeLLM(pick_first)
    result = run_matching(session, dp, llm)
    assert result.activities == 1  # 只有没审核的那条
    assert "Electricity" not in "".join(rank_calls(llm))
    approved = session.scalars(
        select(EfMapping).where(EfMapping.activity_id == acts[0].id)
    ).one()
    assert approved.chosen_factor_id == factor.id and approved.suggestions == []


def test_suggestions_of_each_run_are_kept(session):
    dp = add_datapoint(session, [("Electricity (laptop)", "kWh")])
    first = run_matching(session, dp, FakeLLM(pick_first))
    second = run_matching(session, dp, FakeLLM(pick_first))
    runs = {s.agent_run_id for s in session.scalars(select(MappingSuggestion))}
    assert runs == {first.run_id, second.run_id}  # 历史保留，审核页显示最新一次


def test_only_missing_retries_just_the_failed_and_new_activities(session):
    dp = add_datapoint(session, [("Electricity (laptop)", "kWh"), ("Tap water", "kg")])

    def water_fails(system, user):
        if system != EXPAND_PROMPT and "Tap water" in user:
            raise LLMError("LLM request failed: 500")
        return pick_first(system, user)

    first = run_matching(session, dp, FakeLLM(water_fails))
    assert first.no_suggestion == 1 and first.suggested == 1
    # 之后又导入了一条新活动
    session.add(
        Activity(
            datapoint_id=dp,
            raw_name="Grid power",
            name_scrubbed="Grid power",
            unit="kWh",
            std_unit="kWh",
            flow_type="input",
        )
    )
    session.flush()

    llm = FakeLLM(pick_first)
    second = run_matching(session, dp, llm, only_missing=True)
    asked = "".join(rank_calls(llm))
    assert "Tap water" in asked and "Grid power" in asked  # 失败的 + 新的
    assert "Electricity (laptop)" not in asked  # 已有建议的不再问（省 token）
    assert second.activities == 2 and second.no_suggestion == 0
    assert session.scalars(select(QualityFlag)).all() == []
    # 已有建议的那条还是第一次运行的结果
    electricity = session.scalars(
        select(EfMapping)
        .join(Activity)
        .where(Activity.raw_name == "Electricity (laptop)")
    ).one()
    assert {s.agent_run_id for s in electricity.suggestions} == {first.run_id}
