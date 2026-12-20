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

from app.agent import match, retrieve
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


# ---------- LLM 缓存（11/5 修的两个问题） ----------

RANK_USER = "ACTIVITY\n  name: x\n\nCANDIDATES (id | name)\nC01 | a | unit=kg\nC02 | b | unit=kg"
GOOD = {"candidates": [{"rank": 1, "id": "C02", "reason": "r", "confidence": 0.7}]}
MADE_UP = {"candidates": [{"rank": 1, "id": "C09", "reason": "r", "confidence": 0.7}]}


def test_only_usable_answers_are_cached(tmp_path):
    answers = iter([MADE_UP, GOOD])
    fake = FakeLLM(lambda s, u: next(answers))
    cache = ev.CachingLLM(fake, tmp_path / "cache.json")
    assert cache.complete_json(match.RANK_PROMPT, RANK_USER)[0] == MADE_UP
    # 编造的编号没进缓存 → 重试真的再问一次，拿到能用的回答
    assert cache.complete_json(match.RANK_PROMPT, RANK_USER)[0] == GOOD
    assert cache.complete_json(match.RANK_PROMPT, RANK_USER)[0] == GOOD
    assert (len(fake.calls), cache.hits, cache.rejected) == (2, 1, 1)
    assert ev.usable(match.RANK_PROMPT, RANK_USER, {"no_suitable_factor": True})
    assert not ev.usable(EXPAND_PROMPT, "x", {})


def test_fresh_keeps_other_answers_in_the_file(tmp_path):
    path = tmp_path / "cache.json"
    old = ev.CachingLLM(FakeLLM(lambda s, u: {"q": u}), path)
    old.complete_json(EXPAND_PROMPT, "first")
    old.complete_json(EXPAND_PROMPT, "second")
    old.save()

    fake = FakeLLM(lambda s, u: {"q": u + " again"})
    fresh = ev.CachingLLM(fake, path, fresh=True)
    assert fresh.complete_json(EXPAND_PROMPT, "first")[0] == {"q": "first again"}
    assert fresh.complete_json(EXPAND_PROMPT, "first")[0] == {"q": "first again"}
    assert len(fake.calls) == 1  # 同一次运行里问过的仍然复用
    fresh.save()
    saved = list(json.loads(path.read_text("utf-8")).values())
    # 以前 --fresh 保存后只剩这次问过的；现在 “second” 还在，“first” 换成新回答
    assert sorted(a["q"] for a in saved) == ["first again", "second"]


def test_two_caches_on_one_file_do_not_overwrite_each_other(tmp_path):
    path = tmp_path / "cache.json"
    a = ev.CachingLLM(FakeLLM(lambda s, u: {"q": u}), path)
    b = ev.CachingLLM(FakeLLM(lambda s, u: {"q": u}), path)
    a.complete_json(EXPAND_PROMPT, "from a")
    b.complete_json(EXPAND_PROMPT, "from b")
    a.save()
    b.save()
    assert len(json.loads(path.read_text("utf-8"))) == 2


# ---------- 回归检查（--check）：比较逻辑 ----------


def _row(aid, top1=False, top3=False, retrieved=True, failed=False):
    return {"activity_id": aid, "top1": top1, "top3": top3 or top1,
            "retrieved": retrieved, "failed": failed}  # fmt: skip


def test_outcome_codes_and_rates():
    rows = [
        _row("A1", top1=True),
        _row("A2", top3=True),
        _row("A3"),
        _row("A4", retrieved=False),
        _row("A5", failed=True, retrieved=False),
    ]
    s = ev.summarize_outcome(rows)
    assert s["per_activity"] == {"A1": "1", "A2": "3", "A3": "r", "A4": "x", "A5": "f"}
    # 失败的不进准确率分母（4 条答了）；召回按全部 5 条算
    assert (s["top1"], s["top3"], s["recall"], s["failed"]) == (25.0, 50.0, 60.0, 1)


def _summary(codes: dict) -> dict:
    rows = [
        _row(a, top1=c == "1", top3=c == "3", retrieved=c in "13r", failed=c == "f")
        for a, c in codes.items()
    ]
    return ev.summarize_outcome(rows)


def test_same_results_pass():
    base = _summary({f"A{i}": "1" for i in range(10)})
    ok, lines = ev.compare_to_baseline(base, base)
    assert ok and "0 activities got worse, 0 got better." in lines


def test_a_drop_beyond_tolerance_fails_and_names_the_activities():
    base = _summary({f"A{i}": "1" for i in range(10)})
    now = _summary({**{f"A{i}": "1" for i in range(10)}, "A3": "3"})
    ok, lines = ev.compare_to_baseline(base, now)  # Top-1 100% → 90%
    assert not ok
    assert any(line.startswith("Top-1") and "WORSE" in line for line in lines)
    assert "  worse: A3 (1->3)" in lines


def test_a_small_drop_within_tolerance_passes():
    base = _summary({f"A{i:02d}": "1" for i in range(100)})
    now = _summary({**{f"A{i:02d}": "1" for i in range(100)}, "A07": "x"})
    ok, lines = ev.compare_to_baseline(base, now, tolerance=2.0)  # 只差 1 点
    assert ok and "1 activities got worse, 0 got better." in lines


def test_different_activity_sets_or_many_failures_are_not_comparable():
    base = _summary({"A1": "1", "A2": "1"})
    ok, lines = ev.compare_to_baseline(base, _summary({"A1": "1"}))
    assert not ok and "run the same set" in lines[0]
    ok, lines = ev.compare_to_baseline(base, _summary({"A1": "1", "A2": "f"}))
    assert not ok and "not comparable" in lines[0]


def test_cache_keeps_answers_with_and_without_extra_body_apart(tmp_path):
    # 关掉思考模式的回答不能覆盖原来的（12/7）；没有额外参数时 key 和以前一样，旧缓存照常能用
    path = tmp_path / "cache.json"
    plain = FakeLLM(lambda s, u: {"v": "plain"})
    first = ev.CachingLLM(plain, path)
    first.complete_json("sys", "q")
    first.save()
    no_think = FakeLLM(lambda s, u: {"v": "no-think"})
    no_think.extra_body = {"thinking": {"type": "disabled"}}
    cached = ev.CachingLLM(no_think, path)
    assert cached.complete_json("sys", "q") == (
        {"v": "no-think"},
        100,
    )  # 没有读到旧回答
    old_key = ev.hashlib.sha256(
        ev.json.dumps(["fake", "sys", "q"]).encode()
    ).hexdigest()
    assert cached.cache[old_key] == {"v": "plain"}


# ---------- 12/20：学习曲线、跨行业泛化的分组（不调用 LLM 的部分）----------


def _acts():
    return [
        {"activity_id": f"A{i:04d}", "industry": ind}
        for i, ind in enumerate(
            ["cleaning"] * 20 + ["security"] * 15 + ["professional"] * 10
            + ["cleaning;security"] * 5
        )
    ]  # fmt: skip


def test_contract_order_is_fixed_and_mixes_contracts():
    sources = {"A1": ["c1.xlsx", "c2.xlsx"], "A2": ["s1.xlsx"], "A3": ["p1.xlsx"]}
    order = ev.contract_order(sources)
    assert sorted(order) == ["c1.xlsx", "c2.xlsx", "p1.xlsx", "s1.xlsx"]
    assert ev.contract_order(dict(reversed(sources.items()))) == order


def test_learning_curve_memory_grows_and_never_contains_the_test_activities():
    acts = _acts()
    files = [f"contract{i}.xlsx" for i in range(8)]
    sources = {
        a["activity_id"]: [files[i % 8], files[(i + 3) % 8]] for i, a in enumerate(acts)
    }
    test, memory = ev.curve_sets(acts, sources, steps=(0, 1, 4, 8))
    test_ids = {a["activity_id"] for a in test}
    assert test and memory[0] == []
    sizes = [len(memory[k]) for k in (0, 1, 4, 8)]
    assert sizes == sorted(sizes) and sizes[-1] == len(acts) - len(test)
    for mem in memory.values():
        assert not test_ids & {a["activity_id"] for a in mem}


def test_industry_split_keeps_shared_activities_out_of_both_sides():
    acts = _acts()
    test, others = ev.industry_sets(acts, "cleaning")
    assert len(test) == 20  # 只属于清洁
    assert all("cleaning" not in a["industry"] for a in others)
    assert len(others) == 25  # 安保 15 + 专业服务 10；两个行业都有的 5 条两边都不放


def test_generalization_results_are_merged_into_one_file(tmp_path, monkeypatch):
    path = tmp_path / "g.json"
    monkeypatch.setattr(ev, "GENERALIZATION", path)
    monkeypatch.setattr(ev, "ROOT", tmp_path)
    ev._save_generalization("learning_curve", {"points": [1]})
    ev._save_generalization("industry_transfer", {"cleaning": {}})
    data = json.loads(path.read_text("utf-8"))
    assert set(data) == {"learning_curve", "industry_transfer"}
    assert data["learning_curve"]["points"] == [1]


def test_rates_leave_failed_requests_out_of_the_denominator():
    rows = [
        {"failed": False, "top1": True, "top3": True},
        {"failed": False, "top1": False, "top3": True},
        {"failed": True, "top1": False, "top3": False},
    ]
    assert ev._rates(rows) == {
        "activities": 3,
        "failed": 1,
        "top1": 50.0,
        "top3": 100.0,
    }
