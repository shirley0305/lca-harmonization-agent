"""评估脚本 scripts/evaluate_matching.py 里纠错记忆模拟（--memory-folds）的测试。

真实的评估数据（专家答案）不进仓库，这里用样例因子库 + 几条虚构活动 + FakeLLM（排序总选 C01），不联网。
"""

import csv
import json
import re
import sys
from pathlib import Path

import pytest
from sqlalchemy import select
from test_factor_import import FILES

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import evaluate_matching as ev

from app.agent import retrieve
from app.agent.llm import FakeLLM
from app.agent.match import EXPAND_PROMPT
from app.db import Base, make_engine
from app.factor_import import import_factors
from app.models import CorrectionMemory

ACTS = [  # 虚构：同一活动的两种写法（规范化后相同）+ 一个相似的 + 一个无关的
    {"activity_id": "A1", "activity": "Electricity (office)", "unit": "kWh", "io": "input", "industry": "x"},
    {"activity_id": "A2", "activity": "Electricity office", "unit": "kWh", "io": "input", "industry": "x"},
    {"activity_id": "A3", "activity": "Electricity office lighting", "unit": "kWh", "io": "input", "industry": "x"},
    {"activity_id": "A4", "activity": "Tap water", "unit": "kg", "io": "input", "industry": "x"},
]  # fmt: skip
ANSWERS = {"A1": ["S0001"], "A2": ["S0001"], "A3": ["L001"], "A4": ["E00002"]}
TRUTH = {k: set(v) for k, v in ANSWERS.items()}


def always_first(system, user):
    if system == EXPAND_PROMPT:
        return {"results": [{"id": a["id"], "queries": []} for a in json.loads(user)["activities"]]}  # fmt: skip
    n = len(re.findall(r"^C\d+ \|", user, flags=re.MULTILINE))
    return {"candidates": [{"rank": 1, "id": "C01", "reason": "r", "confidence": 0.8}] if n else []}  # fmt: skip


@pytest.fixture
def sample_library(monkeypatch, tmp_path):
    """评估脚本从真实数据库复制因子库 → 换成样例因子库；输出写到临时文件夹。"""

    def copy_sample(session):
        import_factors(session, **FILES)
        session.commit()

    monkeypatch.setattr(ev, "copy_factor_library", copy_sample)
    monkeypatch.setattr(ev, "OUT", tmp_path)
    retrieve._cache.clear()
    return tmp_path


def llm(path):
    return ev.CachingLLM(FakeLLM(always_first), path / "cache.json")


def test_folds_are_fixed_and_in_range():
    assert ev.fold_of("A1", 5) == ev.fold_of("A1", 5)
    assert {ev.fold_of(f"A{i}", 3) for i in range(100)} == {0, 1, 2}


def test_expert_choices_become_memories_once_per_activity():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    from sqlalchemy.orm import Session

    with Session(engine) as session:
        import_factors(session, **FILES)
        # A1 和 A2 规范化后是同一个活动：只记一条；未知的因子编号跳过
        written = ev.add_memories(
            session,
            ACTS[:3] + [{**ACTS[3], "activity_id": "A9"}],
            ANSWERS | {"A9": ["X999"]},
        )
        assert written == 2
        names = sorted(
            m.activity_name for m in session.scalars(select(CorrectionMemory))
        )
        assert names == ["Electricity (office)", "Electricity office lighting"]
    engine.dispose()


def test_the_same_activity_in_memory_is_ranked_first(sample_library):
    def identity(code):
        return code

    rows, _ = ev.match_and_score(
        ACTS[:1],
        llm(sample_library),
        TRUTH,
        identity,
        {},
        ANSWERS,
        memory_from=ACTS[1:2],
    )
    (row,) = rows
    assert row["memory"] == "exact" and row["top1"] and row["top3"]


def test_the_simulation_compares_with_and_without_memory(sample_library, capsys):
    cache = llm(sample_library)
    ev.memory_simulation(ACTS, ANSWERS, 2, cache, TRUTH, lambda c: c, {})
    out = capsys.readouterr().out
    assert "without memory" in out and "with memory" in out
    with open(sample_library / "matching_eval_memory.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert sorted(r["activity_id"] for r in rows) == ["A1", "A2", "A3", "A4"]
    assert {r["memory"] for r in rows} <= {"exact", "similar", "none"}
    # 不带记忆的那次和平时的评估是同样的问题：第二次运行全部来自缓存
    assert (sample_library / "cache.json").exists()
