"""测试数据整理的脏表格评估（scripts/evaluate_harmonization.py）。

同时是列映射的回归测试：在随机生成的脏表上，列映射可以猜不准，但绝不能“猜错又不提醒”；
研究员改掉被标出来的列后，每张表都要读得完全正确。"""

import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import evaluate_harmonization as eh

from app.agent.llm import FakeLLM
from app.column_mapping import guess_columns


def test_generated_tables_hide_the_header_behind_titles_and_noise():
    rng = random.Random(3)
    truth = eh.truth_flows()
    rows, expected, tricks = eh.make_table(truth, rng)
    header = rows[tricks["title_rows"]]
    assert len(header) == len(expected)
    assert {"name", "quantity", "unit", "stage"} <= set(expected.values())
    # 合计行、空行不算活动：数据行至少有每条活动一行
    assert len(rows) - tricks["title_rows"] - 1 >= len(truth)


def test_messy_numbers_and_units_still_mean_the_same_thing():
    rng = random.Random(1)
    seen = {eh.messy_number(1234.5, rng) for _ in range(50)}
    assert 1234.5 in seen and "1,234.5" in seen
    units = {eh.messy_unit("kWh", rng) for _ in range(50)}
    assert {"kwh", "KWH"} & units


def test_no_column_is_silently_wrong_and_flagged_fixes_make_every_table_correct():
    r = eh.evaluate(40, seed=11)
    assert r["header_row_found"] == 1.0
    assert r["columns"]["wrong_and_not_flagged"] == 0  # 最重要：猜错的都提醒了
    fixed = r["import_after_fixing_flagged_columns"]
    assert fixed["tables_fully_correct"] == 1.0
    assert all(fixed[f] == 1.0 for f in eh.FIELDS)
    # 不审核直接导入会出错：说明标出来的列确实需要人看
    assert r["import_without_any_review"]["tables_fully_correct"] < 1.0


def test_llm_answers_are_used_for_unknown_titles_only():
    asked = []

    def answer(system, user):
        asked.append(user)
        return {"columns": []}  # 什么也不猜：列照旧留给研究员

    rows, _, _ = eh.make_table(eh.truth_flows(), random.Random(5))
    guess_columns(rows, llm=FakeLLM(answer))
    for u in asked:
        assert "Laptop" not in u  # 只发列标题，不发数据
    r = eh.evaluate(5, seed=2, llm=FakeLLM(lambda s, u: {"columns": []}))
    assert r["llm"] is True and r["columns"]["wrong_and_not_flagged"] == 0


def test_main_writes_the_summary(tmp_path, monkeypatch):
    out = tmp_path / "h.json"
    monkeypatch.setattr(sys, "argv", ["x", "--tables", "3", "--out", str(out)])
    eh.main()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["tables"] == 3 and "columns" in data
