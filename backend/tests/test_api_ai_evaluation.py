# ruff: noqa: F811  — client / engine 是从 test_api_inventory 借来的 pytest fixture
"""测试 AI evaluation 页的接口（GET /api/v1/ai-evaluation）：读 docs/evaluation/*.json，缺的、坏的当“没测”。"""

import json

import pytest
from test_api_inventory import client, engine  # noqa: F401

from app.api import ai_evaluation


@pytest.fixture
def eval_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(ai_evaluation, "EVAL_DIR", tmp_path)
    return tmp_path


def write(folder, name, data):
    (folder / name).write_text(json.dumps(data), encoding="utf-8")


def test_reads_every_result_and_picks_the_same_model_for_calibration(client, eval_dir):
    write(eval_dir, "badcases.json", {"model": "openai", "wrong_top1": 3})
    write(eval_dir, "calibration.json", {
        "date": "2026-12-20",
        "models": {"deepseek": {"ece": 0.15}, "openai": {"ece": 0.13}},
    })  # fmt: skip
    write(eval_dir, "harmonization.json", {"tables": 300})
    write(eval_dir, "run_costs.json", {"runs": 2, "run_rows": [{"seconds": 1}]})
    write(eval_dir, "memory_generalization.json", {"learning_curve": {"points": []}})
    write(eval_dir, "report_draft.json", {"current": "fast_draft", "settings": {}})
    r = client.get("/api/v1/ai-evaluation")
    assert r.status_code == 200
    body = r.json()
    assert body["model"] == "openai"
    assert body["calibration"] == {"date": "2026-12-20", "model": "openai", "ece": 0.13}
    assert body["harmonization"]["tables"] == 300
    assert body["report"]["current"] == "fast_draft"
    assert "run_rows" not in body["run_costs"]  # 每次运行的明细页面用不上
    assert body["memory"]["learning_curve"] == {"points": []}


def test_missing_or_broken_files_are_shown_as_not_measured(client, eval_dir):
    write(eval_dir, "calibration.json", {"models": {"deepseek": {"ece": 0.1}}})
    (eval_dir / "badcases.json").write_text("{not json", encoding="utf-8")
    write(eval_dir, "harmonization.json", ["not", "an", "object"])
    body = client.get("/api/v1/ai-evaluation").json()
    assert body["badcases"] is None and body["harmonization"] is None
    assert body["run_costs"] is None and body["memory"] is None
    # 没有错题归因时用校准里的第一个模型
    assert body["model"] == "deepseek" and body["calibration"]["ece"] == 0.1


def test_nothing_measured_yet(client, eval_dir):
    body = client.get("/api/v1/ai-evaluation").json()
    assert body == {
        "model": None, "calibration": None, "badcases": None,
        "harmonization": None, "run_costs": None, "memory": None, "report": None,
    }  # fmt: skip


def test_the_published_results_have_no_activity_names():
    # 仓库里的结果文件随镜像发布：只能有汇总数字
    for name in ai_evaluation.FILES.values():
        path = ai_evaluation.ROOT / "docs" / "evaluation" / name
        if path.exists():
            text = path.read_text(encoding="utf-8")
            assert '"activity"' not in text and "A0001" not in text
