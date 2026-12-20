"""测试 badcase 自动归因脚本（scripts/analyze_badcases.py）：按环节分类、分组、“所有模型都错”、只输出汇总。"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import analyze_badcases as bc


def row(
    aid,
    top1=False,
    top3=False,
    retrieved=True,
    no_suitable=False,
    failed=False,
    conf="0.5",
):
    return {
        "activity_id": aid,
        "activity": f"name {aid}",
        "top1": str(top1),
        "top3": str(top3),
        "retrieved": str(retrieved),
        "no_suitable": str(no_suitable),
        "failed": str(failed),
        "confidence_1": conf,
    }


def test_each_wrong_pick_gets_the_pipeline_step_where_it_went_wrong():
    assert bc.cause(row("a", top1=True, top3=True)) is None
    assert bc.cause(row("a", failed=True)) is None  # 请求失败不算答错
    assert bc.cause(row("a", no_suitable=True, retrieved=False)) == "declined"
    assert bc.cause(row("a", retrieved=False)) == "retrieval_miss"
    assert bc.cause(row("a")) == "ranked_out"
    assert bc.cause(row("a", top3=True)) == "near_miss"


def test_unit_families_tolerate_the_experts_messy_spelling():
    assert bc.unit_family("kwh ") == bc.unit_family("kWh") == "energy"
    assert (
        bc.unit_family("person*km ") == bc.unit_family("metric ton*km") == "transport"
    )
    assert bc.unit_family("#REF!") == bc.unit_family("") == "missing_or_unclear"
    assert bc.direction("Input ") == "input" and bc.direction("") == "not_given"


def test_analysis_counts_causes_confident_errors_groups_and_hard_cases():
    main = [
        row("A1", top1=True, top3=True, conf="0.95"),
        row("A2", top3=True, conf="0.92"),  # 高置信度却错
        row("A3", retrieved=False),
        row("A4"),
        row("A5", failed=True),
    ]
    other = [row("A2", top1=True, top3=True), row("A3"), row("A4")]
    meta = {
        "A1": {"industry": "cleaning", "unit": "kWh", "io": "input"},
        "A2": {"industry": "cleaning;security", "unit": "kg", "io": "output"},
        "A3": {"industry": "security", "unit": "kg", "io": ""},
        "A4": {"industry": "security", "unit": "unit", "io": "input"},
    }
    r = bc.analyse(main, {"openai": other}, meta)
    assert (r["activities"], r["wrong_top1"]) == (4, 3)
    assert {c: v["n"] for c, v in r["causes"].items()} == {
        "retrieval_miss": 1, "ranked_out": 1, "near_miss": 1, "declined": 0,
    }  # fmt: skip
    assert r["confident_wrong"]["n"] == 1
    assert r["confident_wrong"]["share_of_confident"] == 0.5
    # 一个活动可以同时算进两个行业
    assert r["by_industry"]["security"]["activities"] == 3
    assert r["by_industry"]["cleaning"]["top1_accuracy"] == 0.5
    assert r["by_unit"]["mass"]["activities"] == 2
    # 另一个模型答对了 A2 → “都错”的只有 A3、A4
    assert r["hard_for_all_models"]["n"] == 2


def test_output_has_no_activity_names_or_ids(tmp_path, monkeypatch):
    out_dir = tmp_path / "outputs"
    data = tmp_path / "private"
    out_dir.mkdir()
    data.mkdir()
    header = (
        "activity_id,activity,top1,top3,retrieved,no_suitable,failed,confidence_1\n"
    )
    (out_dir / "matching_eval_deepseek.csv").write_text(
        header + "A0001,Secret mop,False,True,True,False,False,0.9\n", encoding="utf-8"
    )
    (data / "activities.csv").write_text(
        "activity_id,activity,unit,io,industry\nA0001,Secret mop,unit,input,cleaning\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(bc, "OUT", out_dir)
    monkeypatch.setattr(bc, "DATA", data)
    result = tmp_path / "badcases.json"
    monkeypatch.setattr(sys, "argv", ["x", "--out", str(result)])
    bc.main()
    text = result.read_text(encoding="utf-8")
    assert json.loads(text)["wrong_top1"] == 1
    assert "Secret" not in text and "A0001" not in text
