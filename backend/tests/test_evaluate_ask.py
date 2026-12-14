"""问答 Agent 评估脚本（scripts/evaluate_ask.py）的测试：数字抽取、出处检查、打分、和基线比。

用 test_api_results.py 的虚构数据集（每功能单位 GWP 0.688851）和剧本式假 LLM，不联网。
"""

# ruff: noqa: F811

import json
import sys
from pathlib import Path

from sqlalchemy.orm import Session
from test_api_results import build, engine  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import evaluate_ask as ev

from app.agent.ask import Answer, Step
from app.agent.llm import ChatReply, ToolCall
from app.lcia import calculate
from app.models import Datapoint


def test_numbers_skip_ones_inside_words():
    text = (
        "Total 828,200 kg CO2-eq (GWP100), 93.3% from C04 in Scope 3; range -1.5 to +2"
    )
    assert ev.numbers(text) == [828200.0, 93.3, 3.0, -1.5, 2.0]


def test_grounding_accepts_the_same_number_or_percent_and_fraction():
    sources = [828200.0, 0.933, 12.5]
    assert ev.grounded_in(828000, sources)  # 四舍五入（差 1% 以内）
    assert ev.grounded_in(93.3, sources)  # 0.933 → 93.3%
    assert ev.grounded_in(0.125, sources)  # 12.5% → 0.125
    assert not ev.grounded_in(5000, sources)


def test_small_integers_and_years_are_not_checked():
    assert not ev.checked(3) and not ev.checked(2026)
    assert ev.checked(21) and ev.checked(0.5) and ev.checked(828200)


def answer(text, tools=("hotspots",), cited=()):
    return Answer(text, [(i, "x") for i in cited], [Step(t, {}) for t in tools], 0)


def test_score_checks_tools_facts_and_grounding():
    case = ev.Case("total", "q", {"hotspots"})
    tool_text = json.dumps({"total_per_functional_unit": 0.6889, "share": "72.6%"})
    good = ev.score(case, answer("It is 0.689 kg, 72.6% from electricity."), tool_text,
                    ev.Expect(numbers=[0.6889]))  # fmt: skip
    assert good.passed
    wrong_tool = ev.score(
        case, answer("It is 0.689.", tools=("overview",)), tool_text, None
    )
    assert not wrong_tool.tools and wrong_tool.used == ["overview"]
    missing = ev.score(case, answer("Electricity is the hotspot."), tool_text,
                       ev.Expect(numbers=[0.6889], activities=[7]))  # fmt: skip
    assert not missing.facts and missing.missing_facts == [
        "number 0.6889",
        "activity 7",
    ]
    invented = ev.score(
        case, answer("It is 0.689, about 5,000 per year."), tool_text, None
    )
    assert not invented.grounded and invented.ungrounded == [5000.0]


def test_unicode_minus_question_numbers_and_entirely(  # 12/14 三个误判
):
    assert ev.numbers("range \u221231.0% / +46.2%") == [-31.0, 46.2]
    case = ev.Case(
        "uncertainty", "How uncertain is the total? Give the 95% range.", {"hotspots"}
    )
    tool_text = json.dumps({"range_relative_to_total": "-31.0% / +46.2%"})
    s = ev.score(
        case, answer("The 95% range is \u221231.0% / +46.2%."), tool_text, None
    )
    assert s.grounded, s.ungrounded
    scopes = ev.Case("scopes", "q", {"hotspots"})
    whole = ev.score(scopes, answer("The footprint is entirely Scope 3."), "{}",
                     ev.Expect(numbers=[100.0]))  # fmt: skip
    assert whole.facts
    part = ev.score(
        scopes, answer("Most of it is Scope 3."), "{}", ev.Expect(numbers=[100.0])
    )
    assert not part.facts


def test_small_numbers_written_as_words_count_as_said():
    case = ev.Case("review", "q", {"hotspots"})
    s = ev.score(
        case,
        answer("Sixteen suggestions are waiting."),
        "{}",
        ev.Expect(numbers=[16.0]),
    )
    assert s.facts
    assert ev.spelled("Twelve of them, not twenty-one") == [12.0, 20.0, 1.0]


def test_a_question_without_expected_tools_only_checks_grounding():
    case = ev.Case("off_topic", "weather?", None)
    s = ev.score(
        case, answer("I can only answer about this study.", tools=()), "{}", None
    )
    assert s.passed


def test_run_case_with_a_scripted_model(engine):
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
        case = next(c for c in ev.CASES if c.id == "total")
        score = ev.run_case(s, dp, result, "", Script(), case)
    assert score.passed and score.used == ["hotspots"]

    # 多轮题：前一轮（由工具现算）在本轮问题之前发给模型
    seen = []

    class Recorder(Script):
        def chat(self, messages, tools, on_delta=None):
            seen.append([m["role"] for m in messages])
            return super().chat(messages, tools, on_delta)

    with Session(engine) as s:
        dp = s.get(Datapoint, dp_id)
        result = calculate(s, dp)
        case = next(c for c in ev.CASES if c.id == "topic_switch")
        ev.run_case(s, dp, result, "", Recorder(), case)
    assert seen[0] == ["system", "user", "assistant", "user"]
    assert {c.id for c in ev.CASES} >= {"follow_up", "topic_switch"}


def test_compare_flags_questions_that_stopped_passing():
    def summary(**flags):
        return {
            "datapoint": 2,
            "passed": sum(flags.values()),
            "questions": len(flags),
            "per_question": {
                q: {"tools": True, "facts": ok, "grounded": True}
                for q, ok in flags.items()
            },
        }

    ok, lines = ev.compare(summary(a=True, b=False), summary(a=True, b=True))
    assert ok and "now passing: b" in lines[1]
    ok, lines = ev.compare(summary(a=True, b=False), summary(a=False, b=False))
    assert not ok and "now failing: a" in lines[1]
    ok, lines = ev.compare(summary(a=True), summary(a=True, b=True))
    assert not ok and "Different questions" in lines[0]


def test_the_chat_cache_reuses_answers_and_skips_empty_ones(tmp_path):
    class Model:
        model, calls = "m", 0

        def chat(self, messages, tools, on_delta=None):
            Model.calls += 1
            if messages[-1]["content"] == "empty":
                return ChatReply()
            return ChatReply(tool_calls=[ToolCall("c1", "overview", "{}")], tokens=5)

    path = tmp_path / "cache.json"
    cache = ev.CachingChat(Model(), path)
    first = cache.chat([{"role": "user", "content": "q"}], [])
    again = cache.chat([{"role": "user", "content": "q"}], [])
    cache.chat([{"role": "user", "content": "empty"}], [])
    cache.chat([{"role": "user", "content": "empty"}], [])
    cache.save()
    assert Model.calls == 3 and cache.hits == 1
    assert again.tool_calls == first.tool_calls and again.tokens == 0
    reread = ev.CachingChat(Model(), path)
    reread.chat([{"role": "user", "content": "q"}], [])
    assert reread.hits == 1 and Model.calls == 3
