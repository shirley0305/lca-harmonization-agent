"""测试追踪报表的 --per-run（scripts/llm_trace_report.py）：每次运行的耗时、token、每条活动平均、切换次数。"""

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import llm_trace_report as rep

from app.db import Base, make_engine
from app.models import AgentRun, CallStatus, Datapoint, LlmCall, Project, RunStatus

T0 = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)


def call(run_id, tin, tout, error=None):
    return LlmCall(
        step="rank", datapoint_id=1, agent_run_id=run_id, model="m", status=CallStatus.OK,
        input_tokens=tin, output_tokens=tout, latency_ms=100, prompt_hash="x" * 12,
        request="r", response="{}", error=error, created_at=T0,
    )  # fmt: skip


def build(session: Session):
    p = Project(name="P")
    dp = Datapoint(project=p, name="S")
    session.add_all([p, dp])
    session.flush()

    def run(kind, total, seconds, status=RunStatus.SUCCEEDED):
        r = AgentRun(
            datapoint_id=dp.id, kind=kind, status=status, model="m", total=total,
            processed=total, started_at=T0, finished_at=T0 + timedelta(seconds=seconds),
        )  # fmt: skip
        session.add(r)
        session.flush()
        return r

    c = run("classify", 10, 5)
    m = run("match", 10, 30)
    failed = run("match", 10, 3, RunStatus.FAILED)
    run("match", 10, 9)  # 没有调用记录（加追踪以前的运行）→ 不算
    session.add_all([
        call(c.id, 100, 900),
        call(m.id, 1000, 500), call(m.id, 1000, 500, error="Fallback to openai: down"),
        call(failed.id, 10, 10),
    ])  # fmt: skip
    session.commit()


def test_per_run_rows_and_summary():
    eng = make_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        build(s)
        rows = rep.per_run(s)
    assert [(r["kind"], r["llm_calls"], r["fallback_calls"]) for r in rows] == [
        ("classify", 1, 0),
        ("match", 2, 1),
    ]
    match = rows[1]
    assert match["seconds"] == 30 and match["seconds_per_activity"] == 3.0
    assert match["tokens_per_activity"] == 300  # (2000 + 1000) / 10
    summary = rep.summarize_runs(rows)
    assert summary["by_kind"]["match"]["fallback_calls"] == 1
    est = summary["estimate_for_70_activities"]
    assert est == {"seconds": round(70 * (0.5 + 3.0)), "tokens": 70 * (100 + 300)}
    eng.dispose()


def test_per_run_json_has_numbers_only(tmp_path, monkeypatch, capsys):
    db = tmp_path / "t.db"
    eng = make_engine(f"sqlite:///{db}")
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        build(s)
    eng.dispose()
    out = tmp_path / "costs.json"
    monkeypatch.setattr(rep, "DATABASE_URL", f"sqlite:///{db}")
    monkeypatch.setattr(sys, "argv", ["x", "--per-run", "--json", str(out)])
    rep.main()
    text = out.read_text(encoding="utf-8")
    data = json.loads(text)
    assert data["runs"] == 2 and len(data["run_rows"]) == 2
    assert '"S"' not in text and '"P"' not in text  # 没有研究名、项目名
    assert "70-activity contract" in capsys.readouterr().out


def test_no_runs_is_reported_plainly(capsys):
    rep.print_runs([], rep.summarize_runs([]))
    assert "No finished runs" in capsys.readouterr().out
