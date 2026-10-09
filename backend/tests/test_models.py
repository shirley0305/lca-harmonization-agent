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


def test_all_14_tables_are_created(session):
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
        "correction_memory",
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
            source=source,
            name=f"Grid electricity {i}",
            unit="kWh",
            gwp100_value=0.4 + i / 100,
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
    factor = models.EmissionFactor(source=source, name="x", unit="kWh", gwp100_value=1)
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
