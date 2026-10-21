"""测试因子匹配的 LLM 部分：prompt 内容、查询扩展和排序回答的检查（防编造）。不调用 LLM。"""

import json

import pytest

from app.agent.match import (
    MAX_QUERIES,
    MatchItem,
    Ranking,
    expand_prompt,
    parse_expansions,
    parse_ranking,
    rank_prompt,
)
from app.agent.retrieve import Candidate

ITEMS = [MatchItem(1, "Uniform", "unit", "input"), MatchItem(2, "Paper", "kg", "input")]
CANDS = [
    Candidate(10, "E00010", "polyester fibre production", "kg", "GLO", "ecoinvent"),
    Candidate(11, "E00011", "market for printed paper", "kg", "RoW", "ecoinvent"),
    Candidate(12, "S0012", "Incineration of other waste", "kg", "SG", "SEFR"),
]


def test_expand_prompt_sends_only_name_and_unit():
    sent = json.loads(expand_prompt(ITEMS))["activities"]
    assert sent == [
        {"id": 1, "activity": "Uniform", "unit": "unit"},
        {"id": 2, "activity": "Paper", "unit": "kg"},
    ]


def test_parse_expansions_keeps_valid_queries_only():
    answer = {
        "results": [
            {
                "id": 1,
                "queries": ["polyester textile", "", 3, *[f"q{i}" for i in range(9)]],
            },
            {"id": 9, "queries": ["not asked"]},
            {"id": 2, "queries": "paper"},  # 不是列表
        ]
    }
    got = parse_expansions(answer, ITEMS)
    assert got == {1: ["polyester textile", *[f"q{i}" for i in range(MAX_QUERIES - 1)]]}
    assert parse_expansions({"results": "oops"}, ITEMS) == {}


def test_rank_prompt_numbers_candidates_and_has_no_codes():
    text = rank_prompt(ITEMS[0], CANDS)
    assert "C01 | polyester fibre production | unit=kg | geo=GLO" in text
    assert "C03 | Incineration of other waste" in text
    assert "E00010" not in text and "direction: input" in text


def test_rank_prompt_shows_source_and_what_local_factors_are_about():
    cands = [
        *CANDS,
        Candidate(13, "L001", "Operating Margin Grid + Upstream", "kWh", "SG", "Literature",
                  "electricity, grid, Singapore"),
        Candidate(14, "E00014", "market for electricity, low voltage", "kWh", "SG", "ecoinvent",
                  "electricity, low voltage"),
    ]  # fmt: skip
    text = rank_prompt(ITEMS[0], cands)
    assert (
        "C04 | Operating Margin Grid + Upstream | unit=kWh | geo=SG | source=Literature | about: electricity, grid, Singapore"
        in text
    )
    # ecoinvent 的名字已经说明产品，不重复 about
    assert (
        "C05 | market for electricity, low voltage | unit=kWh | geo=SG | source=ecoinvent\n"
        in text + "\n"
    )
    assert "about: electricity, low voltage" not in text


def test_rank_system_prompt_states_singapore_practice():
    from app.agent.match import RANK_PROMPT

    for phrase in (
        "Singapore grid factor",
        "incinerated",
        "cleaning consumables",
        "light commercial vehicle",
    ):
        assert phrase in RANK_PROMPT


def test_parse_ranking_keeps_valid_ids_in_rank_order():
    answer = {
        "candidates": [
            {"rank": 2, "id": "C02", "reason": "close", "confidence": 0.4},
            {"rank": 1, "id": "C01", "reason": "made of polyester", "confidence": 0.9},
        ]
    }
    ranking = parse_ranking(answer, CANDS)
    assert [(p.rank, p.factor.code, p.confidence) for p in ranking.picks] == [
        (1, "E00010", 0.9),
        (2, "E00011", 0.4),
    ]
    assert ranking.picks[0].reason == "made of polyester"


@pytest.mark.parametrize(
    "row",
    [
        {"rank": 1, "id": "C04", "confidence": 0.9},  # 超出候选范围（编造）
        {"rank": 1, "id": "E00010", "confidence": 0.9},  # 不是 C 编号
        {"rank": 1, "id": "C01", "confidence": 1.5},  # 置信度不在 0–1
        {"rank": 1, "id": "C01", "confidence": "high"},
    ],
)
def test_parse_ranking_drops_invented_or_malformed_picks(row):
    assert parse_ranking({"candidates": [row]}, CANDS) is None  # 一个都不能用 → 要重试


def test_parse_ranking_keeps_at_most_three_unique_picks():
    rows = [
        {"rank": n, "id": f"C0{c}", "confidence": 0.5}
        for n, c in enumerate([1, 1, 2, 3, 2], 1)
    ]
    ranking = parse_ranking({"candidates": rows}, CANDS * 2)
    assert [p.factor.id for p in ranking.picks] == [10, 11, 12]


def test_no_suitable_factor_is_an_answer_not_a_failure():
    answer = {
        "candidates": [],
        "no_suitable_factor": True,
        "reason": "No UV lamp in the list",
    }
    assert parse_ranking(answer, CANDS) == Ranking(
        no_suitable_factor=True, reason="No UV lamp in the list"
    )
    assert parse_ranking({"candidates": []}, CANDS) is None  # 既没候选也没说明 → 不能用
    assert parse_ranking("oops", CANDS) is None
