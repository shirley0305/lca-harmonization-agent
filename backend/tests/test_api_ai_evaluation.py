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


def test_usage_is_counted_live_from_the_review_decisions(client, engine):
    """12/23 使用指标：按结果分四类、按第 1 名的置信度分三档；批量 / 重新打开 / 一条一条审的用时来自审计日志。"""
    from datetime import UTC, datetime, timedelta

    from sqlalchemy.orm import Session

    from app.models import (
        Activity,
        AgentRun,
        AuditLog,
        Datapoint,
        EfMapping,
        EmissionFactor,
        FactorSource,
        MappingStatus,
        MappingSuggestion,
        Project,
    )

    empty = client.get("/api/v1/ai-evaluation/usage").json()
    assert empty["decided_rows"] == 0 and empty["seconds_per_single_row"] is None

    with Session(engine) as s:
        dp = Datapoint(project=Project(name="P"), name="D")
        source = FactorSource(name="Test", version="1")
        f = [
            EmissionFactor(code=f"F{i}", source=source, name=f"factor {i}", unit="kg")
            for i in range(5)
        ]
        s.add_all([dp, *f])
        s.flush()
        run = AgentRun(datapoint_id=dp.id, kind="match")
        s.add(run)
        s.flush()

        def row(confidence, status, chosen, no_suitable=False):
            a = Activity(datapoint_id=dp.id, raw_name="a", name_scrubbed="a")
            m = EfMapping(activity=a, status=status, chosen_factor_id=chosen,
                          no_suitable_factor=no_suitable)  # fmt: skip
            s.add(m)
            s.flush()
            for rank, factor in enumerate(f[:3], start=1):
                s.add(MappingSuggestion(mapping_id=m.id, factor_id=factor.id, agent_run_id=run.id,
                                        rank=rank, reason="r", confidence=confidence))  # fmt: skip
            return m

        A, R, S = (
            MappingStatus.APPROVED,
            MappingStatus.REJECTED,
            MappingStatus.SUGGESTED,
        )
        row(0.95, A, f[0].id)  # 快速确认档：留用第 1 名
        row(0.92, A, f[1].id)  # 快速确认档：改选第 2 名
        row(0.85, A, f[0].id)  # 比较档：留用
        row(0.5, A, f[4].id)  # 仔细档：搜了别的
        row(0.5, R, None, no_suitable=True)  # 仔细档：没有合适的
        row(0.95, S, f[0].id)  # 还没审：不算
        start = datetime(2026, 12, 23, 9, tzinfo=UTC)
        for minutes, action, actor in [
            (0, "batch_accept", "Ann"),
            (0.5, "accept", "Ann"),  # 30 秒
            (1, "choose", "Ann"),  # 30 秒
            (40, "manual", "Ann"),  # 隔了 39 分钟：休息，不算
            (41.5, "no_suitable", "Ann"),  # 90 秒
            (42, "reopen", "Ann"),
            (5, "accept", "Ben"),  # Ben 的第一次：前面没有，不算
        ]:
            s.add(AuditLog(entity="ef_mapping", entity_id=1, action=action, actor=actor,
                           at=start + timedelta(minutes=minutes)))  # fmt: skip
        s.commit()

    body = client.get("/api/v1/ai-evaluation/usage").json()
    assert (
        body["decided_rows"] == 5 and body["waiting_rows"] == 1 and body["studies"] == 1
    )
    assert body["outcomes"] == {
        "kept_first": 2,
        "picked_other": 1,
        "searched_or_entered": 1,
        "no_suitable": 1,
    }
    assert body["by_group"] == {
        "quick": {"rows": 2, "kept_first": 1},
        "compare": {"rows": 1, "kept_first": 1},
        "careful": {"rows": 2, "kept_first": 0},
    }
    assert body["decisions"] == 6 and body["in_batches"] == 1 and body["reopened"] == 1
    assert body["seconds_per_single_row"] == 30 and body["timed_rows"] == 3
    assert "factor 0" not in json.dumps(body)  # 只有计数，没有名字
