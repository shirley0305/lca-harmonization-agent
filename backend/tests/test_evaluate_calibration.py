"""测试置信度校准脚本（scripts/evaluate_calibration.py）：分组、ECE、AUROC、阈值表、读文件。"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import evaluate_calibration as cal


def test_perfectly_calibrated_points_have_zero_ece():
    # 0.95 那组 20 条对 19 条 → 准确率正好 0.95；0.5 那组 10 条对 5 条
    points = [(0.95, i < 19) for i in range(20)] + [(0.5, i < 5) for i in range(10)]
    r = cal.calibrate(points)
    assert r["ece"] == 0
    assert [b["n"] for b in r["bins"]] == [10, 20]
    assert r["bins"][1]["accuracy"] == 0.95


def test_overconfidence_shows_up_in_ece_and_bins():
    points = [(0.9, i < 5) for i in range(10)]  # 说 90%，只对一半
    r = cal.calibrate(points)
    assert r["ece"] == pytest.approx(0.4)
    assert r["brier"] == pytest.approx((5 * 0.01 + 5 * 0.81) / 10, abs=1e-3)


def test_auroc_measures_whether_confidence_separates_right_from_wrong():
    assert cal.auroc([(0.9, True), (0.8, True), (0.3, False)]) == 1.0
    assert cal.auroc([(0.5, True), (0.5, False)]) == 0.5
    assert cal.auroc([(0.9, True)]) is None  # 没有错的：算不出


def test_threshold_table_and_lowest_threshold_meeting_the_target():
    points = (
        [(0.95, True)] * 9 + [(0.95, False)] + [(0.8, True)] * 5 + [(0.8, False)] * 5
    )
    r = cal.calibrate(points, target=0.9)
    by_t = {t["threshold"]: t for t in r["thresholds"]}
    assert (by_t[0.8]["share"], by_t[0.8]["accuracy"]) == (1.0, 0.7)
    assert (by_t[0.9]["share"], by_t[0.9]["accuracy"]) == (0.5, 0.9)
    assert by_t[0.97]["n"] == 0 and by_t[0.97]["accuracy"] is None
    assert r["lowest_threshold_meeting_target"] == 0.85


def test_wilson_interval_is_wide_for_small_groups():
    low, high = cal.wilson(2, 2)
    assert high == 1.0 and low < 0.4
    assert cal.wilson(0, 0) == (0.0, 0.0)


def test_reads_result_files_and_writes_only_summary_numbers(
    tmp_path, monkeypatch, capsys
):
    path = tmp_path / "matching_eval_x.csv"
    path.write_text(
        "activity_id,activity,confidence_1,failed,top1\n"
        "A1,Secret activity name,0.95,False,True\n"
        "A2,Another name,0.6,False,False\n"
        "A3,Failed one,,True,False\n"
        "A4,No pick,,False,False\n",
        encoding="utf-8",
    )
    out = tmp_path / "calibration.json"
    monkeypatch.setattr(sys, "argv", ["x", "--runs", f"m={path}", "--out", str(out)])
    cal.main()
    text = out.read_text(encoding="utf-8")
    data = json.loads(text)
    assert data["models"]["m"]["activities"] == 2  # 失败、没有第 1 名的不算
    assert "Secret" not in text and "A1" not in text  # 只有汇总数字，可以进仓库
    assert "ECE" in capsys.readouterr().out
