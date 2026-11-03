"""在自己电脑上试研究问答（C1）：用本机数据库里的一个研究和 .env 里的 LLM（DeepSeek），一次问几个问题。

只读：不改数据、不写审计日志（和页面上提问不同）。云端连不上 DeepSeek，所以真实效果在这里看。

用法：
  uv run scripts/try_ask.py                     # 列出所有 datapoint 和它们的 id
  uv run scripts/try_ask.py 2                   # 对 datapoint 2 问下面 QUESTIONS 里的问题
  uv run scripts/try_ask.py 2 "Why is commuting a hotspot?"

每个问题打印：回答、依据的活动、Agent 查了哪些工具（参数）、token 数和用时。
看的时候注意：回答里的数字能不能在工具结果里找到（页面上也一样），有没有答非所问。
"""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select

from app.agent.ask import ask
from app.agent.llm import llm_from_env
from app.db import SessionLocal
from app.lcia import GoalScopeIncomplete, calculate
from app.models import Datapoint

QUESTIONS = [
    "Which activities have data problems?",
    "Which factors still need review, and which suggestions are uncertain?",
    "What are the main hotspots of this study?",
    "Which activity contributes most to climate change, and why?",
    "Which assumptions have the biggest effect on the result?",
    "How sensitive is the result to the choice of emission factors?",
    "What is missing from the result?",
]


def main() -> None:
    with SessionLocal() as session:
        if len(sys.argv) < 2:
            for dp in session.scalars(select(Datapoint).order_by(Datapoint.id)):
                print(f"{dp.id:4}  {dp.project.name} / {dp.name}")
            return
        dp = session.get(Datapoint, int(sys.argv[1]))
        if dp is None:
            sys.exit(f"No datapoint {sys.argv[1]}.")
        result, no_results = None, ""
        try:
            result = calculate(session, dp)
            if not any(c.coverage.with_value for c in result.categories):
                result, no_results = None, "no emission factor has been approved yet"
        except GoalScopeIncomplete:
            no_results = "Goal & Scope is not complete"
        llm = llm_from_env()
        for question in sys.argv[2:] or QUESTIONS:
            start = time.time()
            a = ask(session, dp, result, question, llm, no_results=no_results)
            print(f"\nQ: {question}\nA: {a.answer}")
            print("   based on:", ", ".join(name for _, name in a.activities) or "-")
            for s in a.steps:
                print(
                    f"   - {s.tool} {s.args}"
                    + (f"  ERROR: {s.error}" if s.error else "")
                )
            print(f"   {a.tokens} tokens, {time.time() - start:.1f} s")
        session.rollback()  # 只读


if __name__ == "__main__":
    main()
