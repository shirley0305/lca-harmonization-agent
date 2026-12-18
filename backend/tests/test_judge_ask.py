"""裁判模型评估脚本（scripts/judge_ask.py）的测试：对照组怎么造、裁判回答怎么检查和缓存、一致率和 kappa。

用 test_api_results.py 的虚构数据集和剧本式假 LLM，不联网。
"""

# ruff: noqa: F811

import json
import sys
from pathlib import Path

import pytest
from sqlalchemy.orm import Session
from test_api_results import build, engine  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import evaluate_ask as ev
import judge_ask as ja

from app.agent.llm import ChatReply, FakeLLM, ToolCall
from app.lcia import calculate
from app.models import Datapoint

GOOD = {d: {"pass": True, "reason": "ok"} for d in ja.DIMENSIONS}


def test_wrong_number_changes_the_first_checked_number_and_keeps_its_format():
    text = "In 2026, Scope 3 is 512,400 kg CO2-eq, 61.5% from C04."
    assert (
        ja.wrong_number(text)
        == "In 2026, Scope 3 is 701,988 kg CO2-eq, 61.5% from C04."
    )
    assert ja.wrong_number("It is 0.689 kg.") == "It is 0.944 kg."
    assert (
        ja.wrong_number("3 suggestions wait, from 2025.") is None
    )  # 小整数、年份规则也不核对


def test_swapped_answers_always_come_from_an_unrelated_question():
    ids = [c.id for c in ev.CASES]
    partners = [ja.swap_partner(ids, i) for i in range(len(ids))]
    assert all(
        j is not None and not ja.related(ids[i], ids[j]) for i, j in enumerate(partners)
    )
    assert partners == [ja.swap_partner(ids, i) for i in range(len(ids))]  # 每次一样


def test_judge_replies_are_checked():
    assert ja.parse_verdict(GOOD)["correct"]["pass"] is True
    with pytest.raises(TypeError):
        ja.parse_verdict(
            {"answers_question": {"pass": True}, "correct": {"pass": "yes"}}
        )


def test_majority_and_a_tie_counts_as_fail():
    fail = {**GOOD, "correct": {"pass": False, "reason": "wrong total"}}
    assert ja.majority([GOOD, GOOD, fail])["correct"] is True
    assert ja.majority([GOOD, fail])["correct"] is False
    assert ja.overall(ja.majority([fail])) is False


def test_kappa():
    assert ja.kappa([(True, True), (False, False), (True, True)]) == 1.0
    assert ja.kappa([(True, True), (True, False)]) is None  # 规则全过：kappa 没意义
    assert ja.kappa([(True, True), (False, True), (False, False), (True, False)]) == 0.0


def test_the_prompt_carries_the_evidence_and_cuts_very_long_tool_results():
    p = ja.judge_prompt(
        "And the second?",
        [("Top?", "Electricity.")],
        "x" * (ja.EVIDENCE_LIMIT + 10),
        "Diesel.",
    )
    assert (
        "Q: Top?\nA: Electricity." in p and "truncated" in p and p.endswith("Diesel.")
    )
    assert "used no tools" in ja.judge_prompt(
        "Weather?", [], "", "I can't answer that."
    )


def test_the_judge_is_cached_per_repeat_and_unusable_replies_are_not(tmp_path):
    replies = iter([GOOD, {"bad": 1}, GOOD])
    fake = FakeLLM(answer=lambda s, u: next(replies))
    judge = ja.Judge(fake, tmp_path / "judge.json")
    assert judge.vote("p", 0) is not None
    assert judge.vote("p", 0) is not None and judge.hits == 1  # 同一次：读缓存
    assert judge.vote("p", 1) is None and judge.errors == 1  # 不合格的回答不缓存
    assert judge.vote("p", 1) is not None
    judge.save()
    again = ja.Judge(fake, tmp_path / "judge.json")
    assert again.vote("p", 1) is not None and again.hits == 1 and len(fake.calls) == 3


def test_summary_counts_controls_agreement_and_stability():
    fail = {
        **GOOD,
        "answers_question": {"pass": False, "reason": "answers another question"},
    }
    items = [
        ja.Item("s", "total", "real", "q", "a", True, [GOOD, GOOD, GOOD]),
        ja.Item("s", "issues", "real", "q", "a", True, [fail, fail, GOOD]),
        ja.Item("s", "total", "wrong_number", "q", "a", False, [fail, fail, fail]),
        ja.Item("s", "total", "swapped", "q", "a", True, [fail, GOOD, fail]),
    ]
    s = ja.summarize(items)
    assert s["controls"]["wrong_number"] == {
        "answers": 1,
        "rule_caught": 1,
        "judge_caught": 1,
    }
    assert s["controls"]["swapped"] == {
        "answers": 1,
        "rule_caught": 0,
        "judge_caught": 1,
    }
    assert s["real"]["agreement"] == 0.5 and s["real"]["disagreements"] == ["s issues"]
    assert s["unanimous_share"] == 0.5
    assert s["all"] == {"answers": 4, "agreement": 0.5, "kappa": 0.2}


def test_build_items_adds_known_bad_answers_that_the_rules_score_too(engine):
    dp_id = build(engine)

    class Script:
        model = "script"

        def chat(self, messages, tools, on_delta=None):
            results = [
                json.loads(m["content"]) for m in messages if m["role"] == "tool"
            ]
            if not results:
                return ChatReply(
                    tool_calls=[ToolCall("c1", "hotspots", "{}")], tokens=10
                )
            total = results[0]["total_per_functional_unit"]
            text = f"The total is {total} kg CO2-eq per functional unit."
            return ChatReply(
                tool_calls=[ToolCall("c2", "answer", json.dumps({"text": text}))],
                tokens=10,
            )

    with Session(engine) as s:
        dp = s.get(Datapoint, dp_id)
        result = calculate(s, dp)
        cases = [
            c
            for c in ev.CASES
            if c.id in {"total", "review", "issues", "sensitivity", "missing", "scopes"}
        ]
        rows = [
            ("demo#1", c, ev.run_case(s, dp, result, "", Script(), c)) for c in cases
        ]
    built = ja.build_items(rows)
    kinds = [(i.case, i.kind) for i, _ in built]
    assert (
        ("total", "real") in kinds
        and ("total", "wrong_number") in kinds
        and ("total", "swapped") in kinds
    )
    real = next(i for i, _ in built if (i.case, i.kind) == ("total", "real"))
    bumped = next(i for i, _ in built if (i.case, i.kind) == ("total", "wrong_number"))
    assert real.rule_pass and not bumped.rule_pass  # 改过的数在工具结果里找不到
    prompt = next(p for i, p in built if (i.case, i.kind) == ("total", "real"))
    assert "total_per_functional_unit" in prompt and real.question in prompt
    # 裁判看到的工具结果保留阶段名（数字核对用的那份去掉了名字）
    assert "You answer a researcher's questions" in prompt  # 系统提示词也给裁判
    stage = json.loads(rows[0][2].evidence)["by_stage"][0]["stage"]
    assert stage and stage in prompt
