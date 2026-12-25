"""LoRA 对照实验脚本（scripts/lora/）里不需要 MLX 的部分：按合同切分、训练样例的格式、回答解析和打分。"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "lora"))

import evaluate as ev
import prepare_data as pd


def rows():
    out = []
    for industry, n in (("cleaning", 8), ("security", 4)):
        for i in range(n):
            for act, t1 in (
                ("Laptop", "Materials and equipment"),
                ("Grid power", "Electricity"),
            ):
                out.append({"industry": industry, "source_file": f"{industry}-{i}.xlsx", "activity": act,
                            "unit": "unit", "stage": "Ops", "flow_type": "input", "tier1": t1, "scope": "office"})  # fmt: skip
    return out


def test_whole_contracts_go_to_one_group_and_each_industry_is_tested():
    groups = pd.split_contracts(rows())
    assert set(groups.values()) == {"train", "valid", "test"}
    for industry in ("cleaning", "security"):
        mine = [g for f, g in groups.items() if f.startswith(industry)]
        assert mine.count("test") >= 1 and mine.count("train") >= 1
    assert groups == pd.split_contracts(rows())  # 固定种子：每次一样


def test_duplicates_in_a_group_become_one_case_with_the_majority_answer():
    rs = rows()[:2] * 3 + [{**rows()[0], "tier1": "Waste"}]
    cases = pd.cases(rs)
    assert len(cases) == 2
    assert (
        next(c for c in cases if c["activity"] == "Laptop")["tier1"]
        == "Materials and equipment"
    )


def test_training_examples_are_chat_messages_with_a_json_answer():
    ex = pd.example({"activity": "Laptop", "unit": "unit", "stage": "Ops", "flow_type": "input",
                     "tier1": "Materials and equipment", "scope": "office"})  # fmt: skip
    roles = [m["role"] for m in ex["messages"]]
    assert roles == ["system", "user", "assistant"]
    assert json.loads(ex["messages"][2]["content"]) == {
        "tier1": "Materials and equipment",
        "scope": "office",
    }
    assert json.loads(ex["messages"][1]["content"])["activity"] == "Laptop"


def test_answers_are_parsed_even_with_extra_words():
    assert ev.parse_answer('Sure: {"tier1": "Waste", "scope": "service"} ok') == (
        "Waste",
        "service",
    )
    assert ev.parse_answer("I think it is waste") == (None, None)
    assert ev.parse_answer("{tier1: Waste}") == (None, None)


def test_score_reports_both_right_and_the_unseen_activities():
    base = {"tier1": "Waste", "scope": "office"}
    rs = [
        {**base, "pred_tier1": "Waste", "pred_scope": "office", "unseen": False},
        {**base, "pred_tier1": "Waste", "pred_scope": "service", "unseen": True},
        {**base, "pred_tier1": None, "pred_scope": None, "unseen": True},
        {**base, "pred_tier1": "Waste", "pred_scope": "office", "unseen": True},
    ]
    s = ev.score(rs)
    assert (s["n"], s["tier1"], s["scope"], s["both"]) == (4, 0.75, 0.5, 0.5)
    assert (s["unseen_n"], s["unseen_both"], s["invalid"]) == (3, 0.333, 1)
