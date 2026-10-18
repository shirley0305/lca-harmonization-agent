"""测试活动分类（LangGraph 流水线）：用 FakeLLM，不联网。活动名和数字是虚构的。"""

import json

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.classify import Classification, Item, parse
from app.agent.graph import UNCLASSIFIED, run_classification
from app.agent.llm import FakeLLM, LLMError
from app.agent.scrub import scrub
from app.db import Base, make_engine
from app.models import Activity, AgentRun, Datapoint, Project, QualityFlag, RunStatus

ITEMS = [
    Item(1, "Electricity (laptop)", "kWh", "Operations", "input"),
    Item(2, "Waste (uniform)", "kg", "Demobilisation", None),
]


# ---- parse：只收合法的回答 ----


def test_parse_accepts_valid_answers_and_builds_the_category_name():
    answer = {
        "results": [
            {"id": 1, "tier1": "Electricity", "scope": "office"},
            {"id": 2, "tier1": "Waste", "scope": "service", "flow_type": "output"},
        ]
    }
    got = parse(answer, ITEMS)
    assert got[1] == Classification("Electricity", "office", None)
    assert got[1].category == "Electricity (Office)"
    assert got[2].category == "Waste (Service related)"
    assert got[2].flow_type == "output"


@pytest.mark.parametrize(
    "row",
    [
        {"id": 1, "tier1": "Energy", "scope": "office"},  # 不在清单里
        {"id": 1, "tier1": "Electricity", "scope": "home"},
        {"id": 1, "tier1": "Electricity", "scope": "commute"},  # commute 只配 Transport
        {"id": 9, "tier1": "Electricity", "scope": "office"},  # 没问过的 id
        {"id": 2, "tier1": "Waste", "scope": "service"},  # 该给 flow_type 却没给
        "not a dict",
    ],
)
def test_parse_drops_invalid_answers(row):
    assert parse({"results": [row]}, ITEMS) == {}


def test_parse_survives_answers_of_the_wrong_shape():
    assert parse({}, ITEMS) == {}
    assert parse({"results": "oops"}, ITEMS) == {}


def test_scrub_replaces_company_names_as_whole_words():
    assert scrub("Trip back to Acme HQ", ("acme",)) == "Trip back to [company] HQ"
    assert scrub("Acmeville office", ("acme",)) == "Acmeville office"


# ---- 整条流水线（内存数据库 + FakeLLM）----


@pytest.fixture
def session():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s
    engine.dispose()


def add_datapoint(session, activities):
    """activities：(名字, 单位, 阶段, flow_type)"""
    dp = Datapoint(project=Project(name="P"), name="D")
    session.add(dp)
    session.flush()
    for name, unit, stage, flow_type in activities:
        session.add(
            Activity(
                datapoint_id=dp.id,
                raw_name=name,
                name_scrubbed=name,
                unit=unit,
                std_unit=unit,
                stage=stage,
                flow_type=flow_type,
            )
        )
    session.flush()
    return dp.id


def asked(user: str) -> list[dict]:
    return json.loads(user)["activities"]


def rule_based(system, user, skip=()):
    """按活动名里的关键词回答，像一个总是答对的 LLM；skip 里的名字故意不回答。"""
    results = []
    for a in asked(user):
        if a["activity"] in skip:
            continue
        name = a["activity"].lower()
        if "commute" in name:
            row = {"tier1": "Transport", "scope": "commute"}
        elif name.startswith("electricity"):
            row = {"tier1": "Electricity", "scope": "office"}
        elif name.startswith("waste"):
            row = {"tier1": "Waste", "scope": "service"}
        else:
            row = {"tier1": "Materials and equipment", "scope": "service"}
        if a["flow_type"] is None:
            row["flow_type"] = "output" if name.startswith("waste") else "input"
        results.append({"id": a["id"], **row})
    return {"results": results}


def categories(session, dp):
    rows = session.scalars(
        select(Activity).where(Activity.datapoint_id == dp).order_by(Activity.id)
    )
    return [(a.raw_name, a.category, a.flow_type) for a in rows]


def test_classifies_every_activity_and_records_the_run(session):
    dp = add_datapoint(
        session,
        [
            ("Electricity (laptop)", "kWh", "Operations", "input"),
            ("Waste (uniform)", "kg", "Demobilisation", None),
            ("Employee Commute - Bus", "person*km", "Operations", "input"),
        ],
    )
    llm = FakeLLM(rule_based)
    result = run_classification(session, dp, llm)
    assert categories(session, dp) == [
        ("Electricity (laptop)", "Electricity (Office)", "input"),
        (
            "Waste (uniform)",
            "Waste (Service related)",
            "output",
        ),  # flow_type 由 LLM 补上
        ("Employee Commute - Bus", "Transport (Employee Commute)", "input"),
    ]
    assert (result.classified, result.unclassified, result.tokens) == (3, 0, 100)
    run = session.get(AgentRun, result.run_id)
    assert (
        run.status == RunStatus.SUCCEEDED and run.model == "fake" and run.tokens == 100
    )


def test_identical_activities_are_asked_once(session):
    same = ("Electricity (laptop)", "kWh", "Operations", "input")
    dp = add_datapoint(
        session, [same, same, ("Electricity (laptop)", "kWh", "Setup", "input")]
    )
    llm = FakeLLM(rule_based)
    result = run_classification(session, dp, llm)
    assert len(asked(llm.calls[0][1])) == 2  # 阶段不同的算另一条
    assert result.classified == 3


def test_missing_answers_are_asked_again_once(session):
    dp = add_datapoint(
        session,
        [
            ("Paper", "kg", "Operations", "input"),
            ("Laptop", "unit", "Operations", "input"),
        ],
    )
    first = True

    def forgetful(system, user):  # 第一次漏掉 Laptop，第二次补上
        nonlocal first
        skip = ("Laptop",) if first else ()
        first = False
        return rule_based(system, user, skip)

    llm = FakeLLM(forgetful)
    result = run_classification(session, dp, llm)
    assert len(llm.calls) == 2
    assert [a["activity"] for a in asked(llm.calls[1][1])] == ["Laptop"]  # 只重问漏掉的
    assert result.unclassified == 0


def test_activities_still_unclassified_get_a_quality_flag(session):
    dp = add_datapoint(session, [("Mystery item", "unit", "Operations", "input")])
    llm = FakeLLM(
        lambda s, u: {"results": [{"id": 1, "tier1": "Energy", "scope": "office"}]}
    )
    result = run_classification(session, dp, llm)
    assert len(llm.calls) == 2  # 重试一次后放弃
    assert result.unclassified == 1
    assert categories(session, dp) == [("Mystery item", None, "input")]
    flags = session.scalars(select(QualityFlag)).all()
    assert [f.type for f in flags] == [UNCLASSIFIED]


def test_llm_failures_are_reported_not_counted_as_answers(session):
    dp = add_datapoint(session, [("Paper", "kg", "Operations", "input")])

    def broken(system, user):
        raise LLMError("LLM request failed: 401")

    result = run_classification(session, dp, FakeLLM(broken))
    assert result.unclassified == 1
    assert result.errors == ["LLM request failed: 401"] * 2


def test_running_again_replaces_categories_and_old_flags(session):
    dp = add_datapoint(session, [("Paper", "kg", "Operations", "input")])
    run_classification(session, dp, FakeLLM(lambda s, u: {}))  # 第一次什么都没分出来
    assert len(session.scalars(select(QualityFlag)).all()) == 1
    run_classification(session, dp, FakeLLM(rule_based))
    assert categories(session, dp) == [
        ("Paper", "Materials and equipment (Service related)", "input")
    ]
    assert session.scalars(select(QualityFlag)).all() == []


def test_company_names_are_scrubbed_before_sending(session, monkeypatch, tmp_path):
    names = tmp_path / "companies.txt"
    names.write_text("Acme\n", encoding="utf-8")
    monkeypatch.setenv("COMPANY_NAMES_FILE", str(names))
    from app.agent import scrub as scrub_module

    scrub_module.company_names.cache_clear()
    try:
        dp = add_datapoint(session, [("Trip to Acme HQ", "km", "Operations", "input")])
        llm = FakeLLM(rule_based)
        run_classification(session, dp, llm)
        assert "Acme" not in llm.calls[0][1]
        assert "[company]" in llm.calls[0][1]
    finally:
        scrub_module.company_names.cache_clear()


def test_only_missing_classifies_just_the_activities_without_a_category(session):
    dp = add_datapoint(
        session,
        [
            ("Paper", "kg", "Operations", "input"),
            ("Laptop", "unit", "Operations", "input"),
        ],
    )
    paper = session.scalars(select(Activity).where(Activity.raw_name == "Paper")).one()
    paper.category = "Waste (Office)"  # 已经有类别（研究员改过的也一样）
    session.flush()
    llm = FakeLLM(rule_based)
    result = run_classification(session, dp, llm, only_missing=True)
    assert [a["activity"] for a in asked(llm.calls[0][1])] == ["Laptop"]  # 只问缺的
    assert result.activities == 1
    assert categories(session, dp)[0] == ("Paper", "Waste (Office)", "input")  # 没被动
