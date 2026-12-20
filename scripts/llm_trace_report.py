"""LLM 调用记录的报表（12/7）：每一步调用了几次、失败几次、多慢、用了多少 token，最慢的 5 次是哪些。

记录在 llm_call 表里（系统每调用一次 LLM 记一行，见 backend/app/agent/tracing.py）。
只读：用只读方式打开数据库，不会改任何数据。

用法（Mac 上，项目根目录）：
  uv run scripts/llm_trace_report.py                  # 全部记录
  uv run scripts/llm_trace_report.py --run 42         # 某一次运行（分类 / 匹配）
  uv run scripts/llm_trace_report.py --datapoint 3    # 某一份研究
  uv run scripts/llm_trace_report.py --days 7         # 最近 7 天
  uv run scripts/llm_trace_report.py --show 118       # 看某一次调用的全文（发了什么、回了什么）
  uv run scripts/llm_trace_report.py --per-run        # 每次分类 / 匹配运行：活动数、耗时、token、每条活动平均（12/20）
  uv run scripts/llm_trace_report.py --per-run --json docs/evaluation/run_costs.json   # 同时存一份只有数字的汇总

--per-run 回答“处理一份合同要多久、用多少 token”：只看成功、且有调用记录的运行（12/7 加追踪以前的运行没有记录）；
耗时 = 运行开始到结束（含排队和并发，不是各次调用相加）。JSON 里只有数字和运行类型，没有研究名、活动名。
费用不在这里算（不同服务商价格不同，也不写进公开内容）：用 token 数乘自己的单价即可。
"""

import argparse
import json
import statistics
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import Integer, func, select
from sqlalchemy.orm import Session

from app.agent.tracing import summarize
from app.db import DATABASE_URL, make_engine
from app.models import AgentRun, LlmCall, RunStatus


def read_only(url: str) -> str:
    """SQLite 用只读方式打开（报表绝不写库）；PostgreSQL 原样（只执行 SELECT）。"""
    if url.startswith("sqlite:///") and "mode=ro" not in url:
        return f"sqlite:///file:{url.removeprefix('sqlite:///')}?mode=ro&uri=true"
    return url


def per_run(session: Session) -> list[dict]:
    """每次成功、且有 LLM 调用记录的分类 / 匹配运行一行。"""
    calls = {
        run_id: (n, fin, fout, fb)
        for run_id, n, fin, fout, fb in session.execute(
            select(
                LlmCall.agent_run_id,
                func.count(),
                func.sum(LlmCall.input_tokens),
                func.sum(LlmCall.output_tokens),
                func.sum(LlmCall.error.like("Fallback to %").cast(Integer)),
            )
            .where(LlmCall.agent_run_id.is_not(None))
            .group_by(LlmCall.agent_run_id)
        )
    }
    rows = []
    runs = session.scalars(
        select(AgentRun)
        .where(
            AgentRun.status == RunStatus.SUCCEEDED, AgentRun.finished_at.is_not(None)
        )
        .order_by(AgentRun.id)
    )
    for run in runs:
        if run.id not in calls or not run.total:
            continue
        n, tin, tout, fb = calls[run.id]
        seconds = (_utc(run.finished_at) - _utc(run.started_at)).total_seconds()
        rows.append({
            "run": run.id,
            "kind": run.kind,
            "model": run.model,
            "activities": run.total,
            "seconds": round(seconds, 1),
            "llm_calls": n,
            "input_tokens": tin or 0,
            "output_tokens": tout or 0,
            "fallback_calls": fb or 0,
            "seconds_per_activity": round(seconds / run.total, 2),
            "tokens_per_activity": round(((tin or 0) + (tout or 0)) / run.total),
        })  # fmt: skip
    return rows


def _utc(t: datetime) -> datetime:
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def summarize_runs(rows: list[dict]) -> dict:
    """按运行类型取中位数（运行少时就是那几次的中间值），再估算“一份 70 条活动的合同”分类 + 匹配。"""
    out: dict = {"runs": len(rows), "by_kind": {}}
    for kind in sorted({r["kind"] for r in rows}):
        rs = [r for r in rows if r["kind"] == kind]
        out["by_kind"][kind] = {
            "runs": len(rs),
            "median_activities": statistics.median(r["activities"] for r in rs),
            "median_seconds_per_activity": round(
                statistics.median(r["seconds_per_activity"] for r in rs), 2
            ),
            "median_tokens_per_activity": round(
                statistics.median(r["tokens_per_activity"] for r in rs)
            ),
            "fallback_calls": sum(r["fallback_calls"] for r in rs),
        }
    kinds = out["by_kind"]
    if {"classify", "match"} <= kinds.keys():
        n = 70
        out["estimate_for_70_activities"] = {
            "seconds": round(
                n
                * sum(
                    kinds[k]["median_seconds_per_activity"]
                    for k in ("classify", "match")
                )
            ),
            "tokens": n
            * sum(
                kinds[k]["median_tokens_per_activity"] for k in ("classify", "match")
            ),
        }
    return out


def print_runs(rows: list[dict], summary: dict) -> None:
    if not rows:
        print("No finished runs with recorded LLM calls yet.")
        return
    print(f"{'run':>5} {'kind':<9}{'acts':>6}{'secs':>8}{'calls':>7}{'in tok':>9}{'out tok':>9}"
          f"{'s/act':>7}{'tok/act':>9}{'fallback':>9}")  # fmt: skip
    for r in rows:
        print(f"{r['run']:>5} {r['kind']:<9}{r['activities']:>6}{r['seconds']:>8}{r['llm_calls']:>7}"
              f"{r['input_tokens']:>9}{r['output_tokens']:>9}{r['seconds_per_activity']:>7}"
              f"{r['tokens_per_activity']:>9}{r['fallback_calls']:>9}")  # fmt: skip
    for kind, k in summary["by_kind"].items():
        print(f"{kind}: median {k['median_seconds_per_activity']} s and "
              f"{k['median_tokens_per_activity']} tokens per activity ({k['runs']} runs)")  # fmt: skip
    if "estimate_for_70_activities" in summary:
        e = summary["estimate_for_70_activities"]
        print(
            f"A 70-activity contract (classify + match): about {e['seconds']} s, {e['tokens']:,} tokens"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", type=int, help="only this agent run")
    parser.add_argument("--datapoint", type=int, help="only this study (datapoint)")
    parser.add_argument("--days", type=float, help="only the last N days")
    parser.add_argument("--show", type=int, help="print one call in full")
    parser.add_argument(
        "--per-run", action="store_true", help="time and tokens per agent run"
    )
    parser.add_argument(
        "--json", type=Path, help="with --per-run: save the summary numbers here"
    )
    args = parser.parse_args()

    engine = make_engine(read_only(DATABASE_URL))
    with Session(engine) as session:
        if args.show:
            c = session.get(LlmCall, args.show)
            if c is None:
                sys.exit(f"No LLM call with id {args.show}.")
            print(f"#{c.id}  {c.created_at:%Y-%m-%d %H:%M:%S} UTC  {c.step}  {c.model}  "
                  f"{c.status}  {c.latency_ms} ms  in {c.input_tokens} / out {c.output_tokens}  "
                  f"prompt {c.prompt_hash}  run {c.agent_run_id}  study {c.datapoint_id}")  # fmt: skip
            print("\n--- request ---\n" + c.request)
            print("\n--- response ---\n" + (c.response or "(none)"))
            if c.error:
                print("\n--- error ---\n" + c.error)
            return
        if args.per_run:
            rows = per_run(session)
            summary = summarize_runs(rows)
            print_runs(rows, summary)
            if args.json:
                args.json.parent.mkdir(parents=True, exist_ok=True)
                stamp = {"date": datetime.now(UTC).date().isoformat()}
                args.json.write_text(
                    json.dumps(stamp | summary | {"run_rows": [
                        {k: v for k, v in r.items() if k != "run"} for r in rows
                    ]}, indent=1) + "\n",
                    encoding="utf-8",
                )  # fmt: skip
                print(f"saved: {args.json}")
            return
        since = datetime.now(UTC) - timedelta(days=args.days) if args.days else None
        summary, slowest = summarize(session, args.datapoint, args.run, since)
    if not summary:
        print("No LLM calls recorded yet (run classification, matching or Ask first).")
        return
    print(f"{'step':<10}{'calls':>7}{'failed':>8}{'avg ms':>9}{'p95 ms':>9}"
          f"{'in tok':>10}{'out tok':>10}{'prompts':>9}")  # fmt: skip
    for s in summary:
        print(f"{s.step:<10}{s.calls:>7}{s.failed:>8}{s.avg_ms:>9}{s.p95_ms:>9}"
              f"{s.input_tokens:>10}{s.output_tokens:>10}{s.prompts:>9}")  # fmt: skip
    print("\nSlowest calls (see one with --show ID):")
    for c in slowest:
        print(f"  #{c.id:<6}{c.step:<10}{c.latency_ms:>7} ms  {c.status}")
    print("\nprompts > 1 = the prompt changed in this period (compare before / after).")


if __name__ == "__main__":
    main()
