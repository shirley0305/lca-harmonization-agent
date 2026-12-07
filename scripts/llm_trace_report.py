"""LLM 调用记录的报表（12/7）：每一步调用了几次、失败几次、多慢、用了多少 token，最慢的 5 次是哪些。

记录在 llm_call 表里（系统每调用一次 LLM 记一行，见 backend/app/agent/tracing.py）。
只读：用只读方式打开数据库，不会改任何数据。

用法（Mac 上，项目根目录）：
  uv run scripts/llm_trace_report.py                  # 全部记录
  uv run scripts/llm_trace_report.py --run 42         # 某一次运行（分类 / 匹配）
  uv run scripts/llm_trace_report.py --datapoint 3    # 某一份研究
  uv run scripts/llm_trace_report.py --days 7         # 最近 7 天
  uv run scripts/llm_trace_report.py --show 118       # 看某一次调用的全文（发了什么、回了什么）
"""

import argparse
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy.orm import Session

from app.agent.tracing import summarize
from app.db import DATABASE_URL, make_engine
from app.models import LlmCall


def read_only(url: str) -> str:
    """SQLite 用只读方式打开（报表绝不写库）；PostgreSQL 原样（只执行 SELECT）。"""
    if url.startswith("sqlite:///") and "mode=ro" not in url:
        return f"sqlite:///file:{url.removeprefix('sqlite:///')}?mode=ro&uri=true"
    return url


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", type=int, help="only this agent run")
    parser.add_argument("--datapoint", type=int, help="only this study (datapoint)")
    parser.add_argument("--days", type=float, help="only the last N days")
    parser.add_argument("--show", type=int, help="print one call in full")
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
