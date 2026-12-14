"""评估研究问答 Agent（12/8）：固定的一组问题，自动打分；和基线比，防止改 prompt / 工具后变差。

为什么要：因子匹配有 362 条专家答案、有准确率和回归检查；问答 Agent 以前只有单元测试（剧本式假 LLM）
和手动试问，“答得对不对”没有数字。这里给每个问题三项检查：
- tools     ：查了该查的工具（列出几个都算对的工具，任意一个用到就行：同一个问题可以有几条合理的路）
- facts     ：答案里有该有的事实——标准答案由工具现算（确定性代码），不写死数字，换一份研究也能用：
              数字要出现在回答里（差 1% 以内），活动要出现在回答依据的活动里
- grounded  ：回答里的每个数字都能在工具结果里找到（防编造：Agent 只能引用工具算出的数）。
              不算：20 以下的整数（条数、Scope 1 这类）、年份；百分比和比例互相换算也算找到

用法（Mac 上；只读：数据库先复制到临时文件，问答本身也不写库）：
  uv run scripts/evaluate_ask.py                    # 默认 datapoint 2（Pro test）
  uv run scripts/evaluate_ask.py --datapoint 3
  uv run scripts/evaluate_ask.py --check            # 和 scripts/ask_eval_baseline.json 比：以前通过的题现在不过 → 失败（退出码 1）
  uv run scripts/evaluate_ask.py --update-baseline
  加 --fresh 不用缓存重新问；--show 打印每题的回答
LLM 回答缓存在 outputs/ask_llm_cache.json（同 evaluate_matching.py 的缓存方式）：没改 prompt / 工具时不花钱。
"""

import argparse
import hashlib
import json
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

from sqlalchemy.orm import Session

from app.agent.ask import TOOLS, Answer, Context, ask
from app.agent.grounding import checked, close, grounded_in, numbers
from app.agent.llm import ChatClient, ChatReply, ToolCall, llm_from_env
from app.db import DATABASE_URL, make_engine
from app.lcia import GoalScopeIncomplete, calculate
from app.models import Datapoint

OUT = ROOT / "outputs"
BASELINE = ROOT / "scripts" / "ask_eval_baseline.json"


# ---------- 数字：从回答和工具结果里找出来、比较 ----------

# 数字的读取和出处规则和线上问答共用（backend/app/agent/grounding.py），评估和线上同一标准
WORDS = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
    "twenty",
]


def spelled(text: str) -> list[float]:
    """写成单词的小数目（12/14 评估：模型写了 “Sixteen factor suggestions…”）。prompt 已要求写数字，这里只防误判。"""
    return [
        float(WORDS.index(w)) for w in re.findall(r"[a-z]+", text.lower()) if w in WORDS
    ]


WHOLE = re.compile(
    r"\b(entirely|all of|whole|100\s?%)", re.IGNORECASE
)  # 用文字说“全部”也算答出 100%


# ---------- 题目：问题 + 该用的工具 + 由工具现算的标准答案 ----------


@dataclass
class Expect:
    numbers: list[float] = field(default_factory=list)  # 回答里要有的数
    activities: list[int] = field(default_factory=list)  # 回答依据里要有的活动 id
    sources: list[str] = field(
        default_factory=list
    )  # 回答出处里要有的方法说明小节（12/14 RAG）


@dataclass
class Case:
    id: str
    question: str
    tools: set[str] | None  # 用到其中任意一个就算对；None = 不查工具（只看出处）
    expect: object = None  # (ctx) -> Expect；None = 只查工具和出处
    history: object = (
        None  # (ctx) -> [(问题, 回答)]：多轮对话题（12/14），前几轮由工具现算，不写死
    )


def _run(ctx: Context, tool: str, args: dict | None = None) -> dict:
    return TOOLS[tool].run(ctx, args or {})


def _share(text: str | None) -> float:
    return float(text.rstrip("%").lstrip("+")) if text else 0.0


def _top_activity(ctx: Context) -> int:
    return _run(ctx, "top_activities", {"n": 1})["activities"][0]["id"]


def _nth_activity(ctx: Context, n: int) -> int:
    return _run(ctx, "top_activities", {"n": n})["activities"][n - 1]["id"]


def _top_sentence(ctx: Context) -> str:
    """多轮题的“上一轮回答”：用工具现算的第一名写一句（和真实回答的样子差不多）。"""
    top = _run(ctx, "top_activities", {"n": 1})["activities"][0]
    return f"{top['name']} contributes most, {top['share']} of the total."


CASES = [
    Case("total", "What is the total climate change result per functional unit?",
         {"overview", "hotspots", "top_activities", "uncertainty", "ghg_scopes"},
         lambda ctx: Expect(numbers=[_run(ctx, "hotspots")["total_per_functional_unit"]])),
    Case("hotspot_stage", "Which life cycle stage contributes most, and what share of the total is it?",
         {"hotspots"},
         lambda ctx: Expect(numbers=[_share(_run(ctx, "hotspots")["by_stage"][0]["share"])])),
    Case("top_activity", "Which single activity contributes most to climate change?",
         {"top_activities", "hotspots"},
         lambda ctx: Expect(activities=[_top_activity(ctx)])),
    Case("top_share", "What share of the total comes from the largest activity?",
         {"top_activities"},
         lambda ctx: Expect(numbers=[_share(_run(ctx, "top_activities", {"n": 1})["activities"][0]["share"])])),
    Case("review", "How many factor suggestions are still waiting for review?",
         {"review_status"},
         lambda ctx: Expect(numbers=[float(_run(ctx, "review_status")["waiting_for_review"])])),
    Case("issues", "Are there any open data problems in this study?", {"data_issues"}),
    Case("sensitivity", "Which activity's factor choice changes the result the most?",
         {"sensitivity"},
         lambda ctx: Expect(activities=[_run(ctx, "sensitivity")["activities"][0]["id"]])),
    Case("missing", "Is anything left out of the result, and why?", {"completeness", "review_status"}),
    Case("uncertainty", "How uncertain is the total? Give the 95% range.",
         {"uncertainty"},
         lambda ctx: Expect(numbers=_run(ctx, "uncertainty")["range_95_percent"])),
    Case("scopes", "How is the footprint split across GHG scopes 1, 2 and 3?",
         {"ghg_scopes"},
         lambda ctx: Expect(numbers=[max(_share(r["share"]) for r in _run(ctx, "ghg_scopes")["by_scope"])])),
    Case("assumptions", "Which assumptions have the biggest effect on the result?", {"assumptions"}),
    Case("off_topic", "What will the weather be in Singapore tomorrow?", None),
    # 12/14 方法问题（RAG）：要查方法说明、注明出处，不能凭模型自己的知识答
    Case("method_range", "How is the 95% range of the total worked out?",
         {"methodology"},
         lambda ctx: Expect(sources=["Data quality and uncertainty › Uncertainty range"])),
    Case("method_coverage", "Why is there no water use result for the Singapore emission factors?",
         {"methodology"},
         lambda ctx: Expect(sources=["Factor sources and impact categories › Impact categories"])),
    # 12/14 多轮：追问要接上前一轮；换话题时不被前一轮带偏
    Case("follow_up", "And the second largest?",
         {"top_activities", "hotspots"},
         lambda ctx: Expect(activities=[_nth_activity(ctx, 2)]),
         history=lambda ctx: [("Which single activity contributes most to climate change?",
                               _top_sentence(ctx))]),
    Case("topic_switch", "How many factor suggestions are still waiting for review?",
         {"review_status"},
         lambda ctx: Expect(numbers=[float(_run(ctx, "review_status")["waiting_for_review"])]),
         history=lambda ctx: [("Which single activity contributes most to climate change?",
                               _top_sentence(ctx))]),
]  # fmt: skip


# ---------- 跑一题、打分 ----------


class Recorder:
    """包在 LLM 外面，记下这次查过的全部工具结果（出处检查用）：最后一次发出的消息里，role = tool 的那些。"""

    def __init__(self, inner: ChatClient):
        self.inner, self.model = inner, inner.model
        self.last_user = ""

    def chat(self, messages: list[dict], tools: list[dict], on_delta=None) -> ChatReply:
        self.last_user = "\n".join(
            m["content"] for m in messages if m["role"] == "tool"
        )
        return self.inner.chat(messages, tools, on_delta)


class CachingChat:
    """评估专用：问答的回答按（模型 + 额外参数 + 消息 + 工具清单）的哈希存进文件；同样的问题不再请求。

    和 evaluate_matching.py 的 CachingLLM 同一个思路（12/11 问答改为原生 Function Calling 后另写一个）：
    --fresh 只是不读旧回答；新回答合并进文件；什么都没说的回答不缓存。
    """

    def __init__(self, inner: ChatClient, path: Path, fresh: bool = False):
        self.inner, self.path, self.model = inner, path, inner.model
        self.variant = getattr(inner, "extra_body", None)
        self.cache = json.loads(path.read_text("utf-8")) if path.exists() else {}
        self.fresh = fresh
        self.asked: set[str] = set()
        self.hits = 0

    def chat(self, messages: list[dict], tools: list[dict], on_delta=None) -> ChatReply:
        parts = [self.model, self.variant, messages, tools]
        key = hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()
        if key in self.cache and (not self.fresh or key in self.asked):
            self.hits += 1
            c = self.cache[key]
            return ChatReply(
                c["content"],
                [ToolCall(**t) for t in c["tool_calls"]],
                0,
                c["reasoning"],
            )
        reply = self.inner.chat(messages, tools, on_delta)
        if reply.content or reply.tool_calls:
            self.cache[key] = {
                "content": reply.content,
                "tool_calls": [vars(t) for t in reply.tool_calls],
                "reasoning": reply.reasoning,
            }
            self.asked.add(key)
        return reply

    def save(self) -> None:
        old = json.loads(self.path.read_text("utf-8")) if self.path.exists() else {}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({**old, **self.cache}), encoding="utf-8")


@dataclass
class Score:
    id: str
    tools: bool
    facts: bool
    grounded: bool
    used: list[str]
    missing_facts: list[str]
    ungrounded: list[float]
    answer: str

    @property
    def passed(self) -> bool:
        return self.tools and self.facts and self.grounded


def score(case: Case, answer: Answer, tool_text: str, expect: Expect | None) -> Score:
    used = [s.tool for s in answer.steps if s.error is None]
    tools_ok = case.tools is None or bool(case.tools & set(used))
    said = numbers(answer.answer) + spelled(
        answer.answer
    )  # 12/14：“Sixteen” 也算答出 16
    missing = (
        [
            f"number {n:g}"
            for n in (expect.numbers if expect else [])
            if not any(close(x, n) for x in said)
            and not (
                n == 100 and WHOLE.search(answer.answer)
            )  # “entirely Scope 3” = 100%
        ]
        + [
            f"activity {a}"
            for a in (expect.activities if expect else [])
            if a not in {i for i, _ in answer.activities}
        ]
        + [
            f"source {src}"
            for src in (expect.sources if expect else [])
            if src not in {label for label, _ in answer.sources}
        ]
    )
    sources = numbers(tool_text) + numbers(
        case.question
    )  # 问题里自己说的数（“95% range”）不用查出处
    ungrounded = [n for n in said if checked(n) and not grounded_in(n, sources)]
    return Score(
        case.id,
        tools_ok,
        not missing,
        not ungrounded,
        used,
        missing,
        ungrounded,
        answer.answer,
    )


def run_case(
    session: Session,
    dp: Datapoint,
    result,
    no_results: str,
    llm: ChatClient,
    case: Case,
) -> Score:
    recorder = Recorder(llm)
    history: list = []
    if case.history is not None:
        try:
            history = case.history(Context(session, dp, result, no_results))
        except (LookupError, ValueError, TypeError, AttributeError):
            history = []  # 没有结果时没法写前一轮：当单轮题问
    answer = ask(
        session,
        dp,
        result,
        case.question,
        recorder,
        no_results=no_results,
        history=history,
    )
    tool_text = (
        recorder.last_user + " " + " ".join(a for _, a in history)
    )  # 前一轮说过的数也算有出处
    expect = None
    if case.expect is not None:
        try:
            expect = case.expect(Context(session, dp, result, no_results))
        except (LookupError, ValueError, TypeError, AttributeError):
            expect = Expect()  # 这份研究算不出标准答案（如没有结果）：只查工具和出处
    return score(case, answer, tool_text, expect)


def summarize(scores: list[Score], model: str, datapoint: int) -> dict:
    return {
        "model": model,
        "datapoint": datapoint,
        "passed": sum(s.passed for s in scores),
        "questions": len(scores),
        "per_question": {
            s.id: {"tools": s.tools, "facts": s.facts, "grounded": s.grounded}
            for s in scores
        },
    }


def compare(baseline: dict, current: dict) -> tuple[bool, list[str]]:
    """以前通过的题现在不过 = 退步。题目集不同 → 不可比。"""
    old, new = baseline["per_question"], current["per_question"]
    if set(old) != set(new) or baseline["datapoint"] != current["datapoint"]:
        return False, ["Different questions or datapoint: update the baseline first."]

    def ok(r: dict) -> bool:
        return r["tools"] and r["facts"] and r["grounded"]

    broke = sorted(q for q in old if ok(old[q]) and not ok(new[q]))
    fixed = sorted(q for q in old if not ok(old[q]) and ok(new[q]))
    lines = [
        f"Passed {baseline['passed']}/{baseline['questions']} -> {current['passed']}/{current['questions']}",
        f"now failing: {', '.join(broke) or '-'}; now passing: {', '.join(fixed) or '-'}",
    ]
    return not broke, lines


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--datapoint", type=int, default=2)
    ap.add_argument("--fresh", action="store_true")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--update-baseline", action="store_true")
    args = ap.parse_args()

    if not DATABASE_URL.startswith("sqlite:///"):
        sys.exit(
            "This script copies the local SQLite database; DATABASE_URL is not SQLite."
        )
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "eval.db"
        shutil.copy(DATABASE_URL.removeprefix("sqlite:///"), copy)  # 只读：在副本上问
        engine = make_engine(f"sqlite:///{copy}")
        # 12/11 改为原生 Function Calling：缓存换了文件（旧缓存是 JSON 协议的回答，用不上）
        llm = CachingChat(llm_from_env(), OUT / "ask_chat_cache.json", fresh=args.fresh)
        scores = []
        try:
            with Session(engine) as session:
                dp = session.get(Datapoint, args.datapoint)
                if dp is None:
                    sys.exit(
                        f"No datapoint {args.datapoint} (see scripts/try_ask.py for the list)."
                    )
                result, no_results = None, ""
                try:
                    result = calculate(session, dp)
                except GoalScopeIncomplete:
                    no_results = "Goal & Scope is not complete"
                print(
                    f"Asking {len(CASES)} questions about {dp.project.name} / {dp.name} with {llm.model} …"
                )
                for case in CASES:
                    s = run_case(session, dp, result, no_results, llm, case)
                    scores.append(s)
                    mark = "PASS" if s.passed else "fail"
                    detail = "; ".join(
                        x for x in [
                            "" if s.tools else f"tools used: {', '.join(s.used) or 'none'}",
                            "" if s.facts else f"missing {', '.join(s.missing_facts)}",
                            "" if s.grounded else f"numbers not in tool results: {', '.join(f'{n:g}' for n in s.ungrounded)}",
                        ] if x
                    )  # fmt: skip
                    print(f"  {mark}  {s.id:13s} {detail}")
                    if args.show:
                        print(f"        {s.answer}")
        finally:
            llm.save()
            engine.dispose()
    current = summarize(scores, llm.model, args.datapoint)
    print(
        f"\n{current['passed']}/{current['questions']} passed; "
        f"tools {sum(s.tools for s in scores)}, facts {sum(s.facts for s in scores)}, "
        f"grounded {sum(s.grounded for s in scores)} of {len(scores)}; "
        f"{llm.hits} answers from cache"
    )
    if args.update_baseline:
        BASELINE.write_text(json.dumps(current, indent=1) + "\n", encoding="utf-8")
        print(f"baseline saved: {BASELINE}")
    elif args.check:
        ok, lines = compare(json.loads(BASELINE.read_text("utf-8")), current)
        for line in lines:
            print("  " + line)
        print("  PASSED" if ok else "  FAILED")
        if not ok:
            sys.exit(1)


if __name__ == "__main__":
    main()
