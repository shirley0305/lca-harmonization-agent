"""测试数据库表：用内存里的临时 SQLite，每个测试都是一个全新的空数据库。"""

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.db import Base, make_engine


@pytest.fixture
def session():
    """准备一个全新的空数据库，测试结束后自动丢掉。"""
    engine = make_engine("sqlite://")  # 只有 sqlite:// = 内存数据库，不写文件
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s
    engine.dispose()


def test_all_26_tables_are_created(session):
    tables = set(inspect(session.get_bind()).get_table_names())
    assert tables == {
        "project",
        "datapoint",
        "source_file",
        "activity",
        "quality_flag",
        "app_user",
        "ef_mapping",
        "mapping_suggestion",
        "unit_conversion",
        "agent_run",
        "audit_log",
        "factor_source",
        "emission_factor",
        "impact_category",
        "factor_impact",
        "correction_memory",
        "life_cycle_stage",
        "datapoint_impact_category",
        "process",
        "process_link",
        "llm_call",
        "scenario",
        "ask_feedback",
        "ask_conversation",
        "ask_turn",
        "kb_embedding",
    }


def _make_activity(session) -> models.Activity:
    project = models.Project(name="Demo project")
    datapoint = models.Datapoint(project=project, name="Contract A")
    activity = models.Activity(
        datapoint=datapoint,
        raw_name="Electricity",
        name_scrubbed="Electricity",
        quantity=1200,
        unit="kWh",
    )
    session.add(activity)
    session.commit()
    return activity


def test_project_to_activity_chain(session):
    activity = _make_activity(session)
    # 通过关系从活动一路找回项目
    assert activity.datapoint.project.name == "Demo project"
    assert activity.datapoint.project.datapoints[0].activities[0].unit == "kWh"


def test_mapping_with_top3_suggestions(session):
    activity = _make_activity(session)
    source = models.FactorSource(name="SEFR", version="2026", public_ok=True)
    factors = [
        models.EmissionFactor(
            source=source, code=f"S{i:04d}", name=f"Grid electricity {i}", unit="kWh"
        )
        for i in range(3)
    ]
    run = models.AgentRun(datapoint_id=activity.datapoint_id, model="test")
    mapping = models.EfMapping(activity=activity)
    session.add_all([*factors, run, mapping])
    session.flush()
    for rank, factor in enumerate(factors, start=1):
        session.add(
            models.MappingSuggestion(
                mapping=mapping,
                factor_id=factor.id,
                agent_run_id=run.id,
                rank=rank,
                reason="test",
                confidence=0.9,
            )
        )
    session.commit()

    assert mapping.status == models.MappingStatus.SUGGESTED
    assert [s.rank for s in mapping.suggestions] == [1, 2, 3]
    assert activity.mapping is mapping


def test_one_mapping_per_activity(session):
    activity = _make_activity(session)
    session.add_all(
        [
            models.EfMapping(activity_id=activity.id),
            models.EfMapping(activity_id=activity.id),
        ]
    )
    with pytest.raises(IntegrityError):
        session.commit()


def test_foreign_keys_are_enforced(session):
    session.add(models.Datapoint(project_id=999, name="no such project"))
    with pytest.raises(IntegrityError):
        session.commit()


def test_rank_must_be_1_to_3(session):
    activity = _make_activity(session)
    source = models.FactorSource(name="SEFR", version="2026")
    factor = models.EmissionFactor(source=source, code="S0001", name="x", unit="kWh")
    run = models.AgentRun(datapoint_id=activity.datapoint_id)
    mapping = models.EfMapping(activity=activity)
    session.add_all([factor, run, mapping])
    session.flush()
    session.add(
        models.MappingSuggestion(
            mapping=mapping,
            factor_id=factor.id,
            agent_run_id=run.id,
            rank=4,
            reason="x",
            confidence=0.5,
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()


def test_status_must_be_a_known_value(session):
    """枚举列在数据库层面也只接受规定的值（绕过 Python 直接写 SQL 也不行）。"""
    activity = _make_activity(session)
    session.add(models.EfMapping(activity_id=activity.id))
    session.commit()
    with pytest.raises(IntegrityError):
        session.execute(text("UPDATE ef_mapping SET status = 'maybe'"))
        session.commit()


def _make_factor_with_gwp(session) -> models.EmissionFactor:
    source = models.FactorSource(name="SEFR", version="2026")
    gwp = models.ImpactCategory(
        code="gwp100", method="IPCC 2021", name="climate change", unit="kg CO2-eq"
    )
    factor = models.EmissionFactor(source=source, code="S0001", name="x", unit="kWh")
    factor.impacts.append(models.FactorImpact(category=gwp, value=0.41))
    session.add(factor)
    session.commit()
    return factor


def test_factor_has_one_value_per_category(session):
    factor = _make_factor_with_gwp(session)
    assert factor.impacts[0].category.code == "gwp100"
    assert factor.impacts[0].value == 0.41


def test_same_factor_and_category_only_once(session):
    """同一个因子、同一个指标只能有一个值。"""
    factor = _make_factor_with_gwp(session)
    category = factor.impacts[0].category
    session.add(models.FactorImpact(factor=factor, category=category, value=0.5))
    with pytest.raises(IntegrityError):
        session.commit()


def test_factor_code_is_unique(session):
    source = models.FactorSource(name="SEFR", version="2026")
    session.add_all(
        [
            models.EmissionFactor(source=source, code="S0001", name="a", unit="kWh"),
            models.EmissionFactor(source=source, code="S0001", name="b", unit="kWh"),
        ]
    )
    with pytest.raises(IntegrityError):
        session.commit()
