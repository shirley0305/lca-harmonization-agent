"""报告草稿评估脚本（scripts/evaluate_report.py）的测试：统计怎么算、缓存、和基线比、整条流程能跑通。

用 test_api_results.py 的虚构数据集和假 LLM，不联网。
"""

import sys
from pathlib import Path

from test_api_results import build

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import evaluate_report as ev

from app.agent import report
from app.agent.llm import FakeLLM
from app.db import make_engine
from app.models import Base


def section(text, flags=(), rewritten=False, error=None):
    return {
        "title": "T",
        "text": text,
        "flags": list(flags),
        "rewritten": rewritten,
        "error": error,
    }


def test_score_counts_flags_first_pass_and_numbers_repeated_across_sections():
    snap = {
        "planned_by": "planner",
        "sections": [
            section("The total is 1,122 and stationery is 49.8%."),
            section(
                "Stationery gives 49.8% and 812.3 more.", flags=[812.3], rewritten=True
            ),
            section("", error="LLM down"),
        ],
    }
    s = ev.score_run(snap)
    assert (s["sections"], s["errors"], s["first_pass_clean"]) == (3, 1, 1)
    assert (s["numbers"], s["flagged"], s["sections_with_flags"]) == (4, 1, 1)
    # 1122、49.8、812.3 三个不同的数，49.8 出现在两节
    assert (s["distinct_numbers"], s["repeated_numbers"]) == (3, 1)
    # 49.8 是概况里的主数字（概况写的是比例 0.498）：不算细节重复
    d = ev.score_run(snap, headline={0.498})
    assert (d["distinct_detail"], d["repeated_detail_numbers"]) == (2, 0)


def test_summary_uses_totals_and_compare_only_fails_when_worse():
    runs = [
        {"planned_by": "planner", "sections": 2, "errors": 0, "first_pass_clean": 2, "numbers": 10,
         "flagged": 0, "distinct_numbers": 8, "repeated_numbers": 2, "words": [80, 100], "seconds": 30.0},
        {"planned_by": "default", "sections": 2, "errors": 0, "first_pass_clean": 1, "numbers": 10,
         "flagged": 2, "distinct_numbers": 8, "repeated_numbers": 0, "words": [90, 110], "seconds": 40.0},
    ]  # fmt: skip
    calls = [{"run": 0, "step": "plan", "tokens": 100, "seconds": 1},
             {"run": 0, "step": "write", "tokens": 300, "seconds": 2},
             {"run": 1, "step": "write", "tokens": 500, "seconds": 2}]  # fmt: skip
    s = ev.summarize(runs, calls)
    assert s["planner_fallbacks"] == 1
    assert (s["first_pass_clean"], s["flag_rate"], s["repeated"]) == (0.75, 0.1, 0.125)
    assert (s["tokens_median"], s["seconds_median"], s["words_median"]) == (
        450,
        35.0,
        95,
    )
    assert s["tokens_by_step"] == {"plan": 50, "write": 400}

    ok, _ = ev.compare(s, s | {"flag_rate": 0.11, "repeated": 0.2})  # 小幅波动不算
    assert ok
    ok, lines = ev.compare(s, s | {"flag_rate": 0.2})
    assert not ok and any("flag_rate" in x and "WORSE" in x for x in lines)
    ok, _ = ev.compare(s, s | {"section_errors": 1})
    assert not ok


def test_a_full_run_on_a_copy_of_a_database_file_with_the_cache(tmp_path):
    db = tmp_path / "study.db"
    engine = make_engine(f"sqlite:///{db}")
    Base.metadata.create_all(engine)
    dp = build(engine)
    engine.dispose()
    asked = []

    def answer(system, user):
        asked.append(system)
        if system == report.PLAN_PROMPT:
            return {"sections": [
                {"title": "Results", "brief": "Totals.", "sources": ["hotspots"]},
                {"title": "Limitations", "brief": "Gaps.", "sources": ["completeness"]},
            ]}  # fmt: skip
        return {"paragraphs": ["Nothing large here."]}

    rec = ev.Recorder(FakeLLM(answer), tmp_path / "cache.json", fresh=False)
    scored = ev.run_once(db, dp, rec, 0, show=False)
    assert (scored["sections"], scored["errors"], scored["flagged"]) == (2, 0, 0)
    assert [c["step"] for c in rec.calls].count("write") == 2
    rec.save()

    # 第二次：同一个“第几次”全部从缓存来，不再问 LLM
    asked.clear()
    again = ev.Recorder(FakeLLM(answer), tmp_path / "cache.json", fresh=False)
    ev.run_once(db, dp, again, 0, show=False)
    assert asked == [] and again.hits == 4  # planner + 2 writer + editor


def test_publish_keeps_only_the_demo_study_and_the_other_settings(
    tmp_path, monkeypatch
):
    # 12/21：AI evaluation 页只放演示研究的汇总数字；真实库的结果不公开；另一种设置的旧结果保留
    path = tmp_path / "report_draft.json"
    path.write_text(
        '{"settings": {"thinking_on": {"flagged": 0}}, "current": "fast_draft"}',
        encoding="utf-8",
    )
    monkeypatch.setattr(ev, "PUBLISHED", path)
    monkeypatch.setenv("REPORT_LLM_EXTRA_BODY", '{"thinking": {"type": "disabled"}}')
    demo = {
        "date": "d",
        "model": "m",
        "runs": 3,
        "flagged": 0,
        "numbers": 260,
        "tokens_median": 23423,
        "words": [1],
    }
    assert ev.publish({"app.db#4": demo}, "full") is None
    out = ev.publish({"app.db#4": demo, "demo.db#1": demo}, "full")
    assert out["settings"]["thinking_on"] == {"flagged": 0}
    assert out["settings"]["fast_draft"] == {
        "numbers": 260,
        "flagged": 0,
        "tokens_median": 23423,
    }
    assert ev.setting_name("thinking-on") == "thinking_on"
