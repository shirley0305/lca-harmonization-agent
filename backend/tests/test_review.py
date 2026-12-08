"""测试复核 Agent（12/7 实验）：第二个模型复核没把握的第 1 名。用样例因子库 + FakeLLM，不联网。"""

from sqlalchemy import select
from test_agent_match_graph import add_datapoint, pick_first, session  # noqa: F401

from app.agent.llm import FakeLLM, LLMError
from app.agent.match import (
    RANK_PROMPT,
    REVIEW_PROMPT,
    Pick,
    Ranking,
    apply_review,
    parse_review,
)
from app.agent.match_graph import run_matching
from app.agent.retrieve import Candidate
from app.models import EfMapping


def cand(i: int) -> Candidate:
    return Candidate(
        id=i, code=f"S{i}", name=f"factor {i}", unit="kWh", geography="SG",
        source="SEFR", reference_product="",
    )  # fmt: skip


CANDS = [cand(1), cand(2), cand(3), cand(4)]
RANKING = Ranking(
    picks=[
        Pick(CANDS[0], 1, 0.6, "a"),
        Pick(CANDS[1], 2, 0.5, "b"),
        Pick(CANDS[2], 3, 0.4, "c"),
    ]
)


def test_review_prompt_shares_the_ranking_rules():
    assert "Singapore grid factor" in REVIEW_PROMPT and "Rules:" in REVIEW_PROMPT
    assert REVIEW_PROMPT[:80] != RANK_PROMPT[:80]  # 调用追踪按开头认出是哪一步


def test_parse_review_rejects_invented_ids_and_bad_confidence():
    assert (
        parse_review({"best": "C02", "confidence": 0.8, "reason": "x"}, CANDS).factor.id
        == 2
    )
    assert parse_review({"best": "C09", "confidence": 0.8}, CANDS) is None  # 编造
    assert parse_review({"best": "C02", "confidence": 2}, CANDS) is None
    assert parse_review({}, CANDS) is None


def test_agreeing_review_keeps_the_ranking():
    best = parse_review({"best": "C01", "confidence": 0.9, "reason": "ok"}, CANDS)
    assert apply_review(RANKING, best) is RANKING


def test_a_disagreeing_review_moves_its_pick_to_first():
    # 复核选的是原来的第 2 名 → 换到第 1，原第 1 顺延
    best = parse_review({"best": "C02", "confidence": 0.8, "reason": "fits"}, CANDS)
    picks = apply_review(RANKING, best).picks
    assert [p.factor.id for p in picks] == [2, 1, 3]
    assert [p.rank for p in picks] == [1, 2, 3]
    assert picks[0].reason == "Reviewer: fits" and picks[0].confidence == 0.8
    # 复核选的是 Top-3 以外的候选 → 放第 1，原来的第 3 名挤出去
    best = parse_review({"best": "C04", "confidence": 0.7, "reason": "y"}, CANDS)
    assert [p.factor.id for p in apply_review(RANKING, best).picks] == [4, 1, 2]


def _first_picks(session):  # noqa: F811
    return {
        m.activity_id: m.suggestions[0].reason
        for m in session.scalars(select(EfMapping))
    }


def test_the_reviewer_only_sees_low_confidence_picks_and_can_change_them(session):  # noqa: F811
    add_datapoint(session, [("Electricity", "kWh"), ("Diesel", "L")])
    asked = []

    def review(system, user):
        assert system == REVIEW_PROMPT
        asked.append(user)
        return {"best": "C02", "agree": False, "confidence": 0.85, "reason": "better"}

    run_matching(session, 1, FakeLLM(pick_first), reviewer=FakeLLM(review))
    # pick_first 给第 1 名的置信度是 0.8 < 0.9 → 两条都复核
    assert len(asked) == 2 and "FIRST EXPERT'S TOP 3" in asked[0]
    assert set(_first_picks(session).values()) == {"Reviewer: better"}


def test_without_a_reviewer_or_when_it_fails_nothing_changes(session):  # noqa: F811
    add_datapoint(session, [("Electricity", "kWh")])
    run_matching(session, 1, FakeLLM(pick_first))
    assert set(_first_picks(session).values()) == {"pick 1"}

    def broken(system, user):
        raise LLMError("down")

    result = run_matching(session, 1, FakeLLM(pick_first), reviewer=FakeLLM(broken))
    assert set(_first_picks(session).values()) == {"pick 1"}
    assert any(e.startswith("review:") for e in result.errors)
