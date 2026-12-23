"""评估报告草稿 Agent（12/21）：在演示库上把整份报告跑几次，量出“数字对不对、各节重不重复、花多少”。

为什么要：报告草稿以前只有单元测试（假 LLM）和用户看截图，改了写作提示以后好没好，只能凭感觉。
这里每次跑完整流程（gather → planner → 研究员直接批准大纲 → 并行 writer → checker），统计：
- planner_fallbacks ：planner 出错、退回默认大纲的次数
- first_pass_clean  ：第一次写就没有对不上的数字的节（没被 checker 退回）占比
- flag_rate         ：最终正文里要查的数字中，仍对不上（标黄）的占比
- repeated          ：同一个数字出现在两节以上的占比（各节互相重复的程度；12/21 让 writer 知道别的节写什么）
- repeated_detail   ：同上，但不算研究概况（overview）里的主数字（总量、功能单位等本来就该在几节里出现），
                      只看细节数字的重复——更能说明各节有没有重复讲同一件事
- words             ：每节词数（中位数）；tables：writer 附带的小表（12/23 起，表里的数也核对、也计入上面各项）
- summary_flagged   ：editor 写的摘要里对不上（各节正文里没有）的数字；notes：editor 给研究员的全文提示条数
- tokens / seconds  ：每份报告的 token 和耗时（中位数），以及 plan / write / edit 各占多少 token；
                      seconds 是这次实际跑的墙钟时间（读缓存时接近 0），llm_seconds 是各次调用耗时之和
                      （并行的 writer 会重叠，所以比墙钟时间长；读缓存时用当时记下的耗时）
数字的读取和“要不要查”的规则和线上 checker 一样（app/agent/grounding.py）。

用法（Mac 上；只读：数据库先复制到临时文件，进度存在内存里，不碰 data/checkpoints.db）：
  uv run scripts/evaluate_report.py                     # 演示库 data/demo.db 的研究 1，跑 3 次
  uv run scripts/evaluate_report.py --runs 8 --study data/demo.db#1 --study data/app.db#4   # 两份研究各 8 次（基线按研究存）
  uv run scripts/evaluate_report.py --runs 5
  uv run scripts/evaluate_report.py --variant no-others  # 对照组：不告诉 writer 别的节写什么（第一版）
  uv run scripts/evaluate_report.py --variant no-thinking  # writer / editor 关掉 DeepSeek 思考模式（省 token、快）
  uv run scripts/evaluate_report.py --variant thinking-on --publish   # 一直推理的对照组，结果写进 AI evaluation 页
  uv run scripts/evaluate_report.py --publish           # 现在的设置（.env 里快写 + 退回时推理），写进 AI evaluation 页
  uv run scripts/evaluate_report.py --check             # 和 scripts/report_eval_baseline.json 比，变差就失败（退出码 1）
  uv run scripts/evaluate_report.py --update-baseline
  加 --fresh 不用缓存重新问；--show 打印每节正文
LLM 回答缓存在 outputs/report_llm_cache.json（按“第几次 + 提示词”存，没改提示词时重跑不花钱；
同一份提示词第 1、2、3 次分开存，所以几次之间的差异是真的）。
"""

import argparse
import hashlib
import json
import os
import shutil
import statistics
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy.orm import Session

from app.agent import report
from app.agent.grounding import checked, grounded_in, numbers
from app.agent.llm import _OPTIONS as llm_options
from app.agent.llm import LLMClient, llm_from_env
from app.db import make_engine

OUT = ROOT / "outputs"
BASELINE = ROOT / "scripts" / "report_eval_baseline.json"
PUBLISHED = (
    ROOT / "docs" / "evaluation" / "report_draft.json"
)  # AI evaluation 页读它（只放演示研究的汇总数字）
PUBLIC_DB = "demo.db"
KEEP = (
    "numbers",
    "flagged",
    "first_pass_clean",
    "tokens_median",
    "llm_seconds_median",
    "seconds_median",
)


def setting_name(variant: str) -> str:
    """这次跑的是哪种写作设置：一直推理 / 快写 + 退回时推理（.env 设了 REPORT_LLM_EXTRA_BODY）。"""
    if variant == "thinking-on" or not report.writing_options():
        return "thinking_on"
    return "fast_draft"


def publish(results: dict[str, dict], variant: str) -> dict | None:
    """把演示研究的结果写进 docs/evaluation/report_draft.json 的对应设置下（其他设置的旧结果保留）。
    真实库的结果不公开。"""
    demo = next((v for k, v in results.items() if k.startswith(f"{PUBLIC_DB}#")), None)
    if demo is None:
        return None
    old = (
        json.loads(PUBLISHED.read_text(encoding="utf-8")) if PUBLISHED.exists() else {}
    )
    name = setting_name(variant)
    settings = old.get("settings", {}) | {name: {k: demo[k] for k in KEEP if k in demo}}
    out = {
        "date": demo["date"], "study": "demo study", "model": demo["model"], "runs": demo["runs"],
        "settings": settings, "current": old.get("current", "fast_draft"),
    }  # fmt: skip
    PUBLISHED.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    return out


CACHE = OUT / "report_llm_cache.json"

# --check 允许的波动（LLM 每次写得不一样，小幅变化不算变差）
TOLERANCE = {
    "flag_rate": 0.02,
    "first_pass_clean": 0.15,
    "repeated": 0.10,
    "repeated_detail": 0.10,
}


def step_of(system: str) -> str:
    if system == report.PLAN_PROMPT:
        return "plan"
    if system == report.WRITE_PROMPT:
        return "write"
    if system == report.EDIT_PROMPT:
        return "edit"
    return "other"


class Recorder:
    """包住真 LLM：按“第几次 + 提示词”缓存回答，记下每次调用的步骤、token、耗时（缓存命中时用当时记下的）。
    writer 是并行的，所以加锁。"""

    def __init__(self, llm: LLMClient | None, path: Path, fresh: bool):
        self.llm = llm
        self.model = getattr(llm, "model", "cache")
        self.path = path
        self.cache: dict = {}
        if path.exists() and not fresh:
            self.cache = json.loads(path.read_text(encoding="utf-8"))
        self.lock = threading.Lock()
        self.run = 0
        self.calls: list[dict] = []
        self.hits = 0

    def complete_json(self, system: str, user: str) -> tuple[dict, int]:
        # 服务商参数也进 key：关掉思考模式的回答和开着的分开存（12/21）；没设参数时 key 和以前一样，旧缓存照用。
        # 读这次请求实际带的参数（checker 退回后的重写不带）
        options = llm_options.get()
        prefix = f"{self.run}\n" + (f"{json.dumps(options)}\n" if options else "")
        key = hashlib.sha256(f"{prefix}{system}\n{user}".encode()).hexdigest()
        with self.lock:
            hit = self.cache.get(key)
        if hit is None:
            if self.llm is None:
                raise report.LLMError("Not in the cache and no LLM configured.")
            t = time.perf_counter()
            answer, tokens = self.llm.complete_json(system, user)  # 出错照常抛给 writer
            usage = getattr(self.llm, "last_usage", None)  # 输出 token 含思考过程
            hit = {
                "answer": answer,
                "tokens": tokens,
                "seconds": time.perf_counter() - t,
                "output_tokens": getattr(usage, "completion_tokens", None),
            }
            with self.lock:
                self.cache[key] = hit
        else:
            with self.lock:
                self.hits += 1
        with self.lock:
            self.calls.append(
                {"run": self.run, "step": step_of(system), "tokens": hit["tokens"], "seconds": hit["seconds"],
                 "output_tokens": hit.get("output_tokens")}
            )  # fmt: skip
        return hit["answer"], hit["tokens"]

    def save(self) -> None:
        OUT.mkdir(exist_ok=True)
        self.path.write_text(json.dumps(self.cache), encoding="utf-8")


def checked_numbers(text: str) -> list[float]:
    """正文里线上 checker 会查的数（小整数、年份不查）。"""
    return [n for n in numbers(text) if checked(n)]


def _is_headline(n: float, headline: set[float] | None) -> bool:
    """和概况里的某个数一样（含百分比 / 比例换算、四舍五入）就算主数字。"""
    return bool(headline) and grounded_in(n, list(headline))


def score_run(snap: dict, headline: set[float] | None = None) -> dict:
    """一份报告的统计（只看正文，和页面上看到的一样）。headline = 研究概况里的数（主数字）。"""
    sections = snap["sections"]
    ok = [s for s in sections if not s.get("error")]
    # 正文 + 表格（12/23）：表里的数也算
    per_section = [
        {round(n, 6) for n in checked_numbers(report.section_body(s))} for s in ok
    ]
    seen: dict[float, int] = {}
    for nums in per_section:
        for n in nums:
            seen[n] = seen.get(n, 0) + 1
    return {
        "planned_by": snap["planned_by"],
        "sections": len(sections),
        "errors": len(sections) - len(ok),
        "first_pass_clean": sum(1 for s in ok if not s["rewritten"]),
        "numbers": sum(len(checked_numbers(report.section_body(s))) for s in ok),
        "tables": sum(1 for s in ok if s.get("table")),
        "flagged": sum(len(s["flags"]) for s in ok),
        "sections_with_flags": sum(1 for s in ok if s["flags"]),
        "distinct_numbers": len(seen),
        "repeated_numbers": sum(1 for c in seen.values() if c > 1),
        "distinct_detail": sum(1 for n in seen if not _is_headline(n, headline)),
        "repeated_detail_numbers": sum(
            1 for n, c in seen.items() if c > 1 and not _is_headline(n, headline)
        ),
        "words": [len(s["text"].split()) for s in ok],
        "summary_flagged": len((snap.get("summary") or {}).get("flags") or []),
        "summary_error": bool((snap.get("summary") or {}).get("error")),
        "notes": len((snap.get("summary") or {}).get("notes") or []),
    }


def summarize(runs: list[dict], calls: list[dict]) -> dict:
    """几次合在一起：比例按总数算（不是各次比例的平均），token / 耗时取每份报告的中位数。"""
    ok_sections = sum(r["sections"] - r["errors"] for r in runs)
    numbers_ = sum(r["numbers"] for r in runs)
    distinct = sum(r["distinct_numbers"] for r in runs)
    detail = sum(r.get("distinct_detail", 0) for r in runs)
    per_run_tokens = [
        sum(c["tokens"] for c in calls if c["run"] == i) for i in range(len(runs))
    ]
    per_run_seconds = [r["seconds"] for r in runs]
    # 读缓存时墙钟时间没意义：用缓存里记下的当时每次调用的耗时，算“LLM 调用耗时之和”
    per_run_llm = [
        sum(c["seconds"] for c in calls if c["run"] == i) for i in range(len(runs))
    ]
    steps = sorted({c["step"] for c in calls})
    return {
        "runs": len(runs),
        "planner_fallbacks": sum(1 for r in runs if r["planned_by"] != "planner"),
        "sections": ok_sections + sum(r["errors"] for r in runs),
        "section_errors": sum(r["errors"] for r in runs),
        "first_pass_clean": round(sum(r["first_pass_clean"] for r in runs) / ok_sections, 3) if ok_sections else None,
        "numbers": numbers_,
        "flagged": sum(r["flagged"] for r in runs),
        "flag_rate": round(sum(r["flagged"] for r in runs) / numbers_, 3) if numbers_ else None,
        "repeated": round(sum(r["repeated_numbers"] for r in runs) / distinct, 3) if distinct else None,
        "repeated_detail": round(sum(r.get("repeated_detail_numbers", 0) for r in runs) / detail, 3) if detail else None,
        "summary_flagged": sum(r.get("summary_flagged", 0) for r in runs),
        "summary_errors": sum(1 for r in runs if r.get("summary_error")),
        "notes_median": statistics.median([r.get("notes", 0) for r in runs] or [0]),
        "tables": sum(r.get("tables", 0) for r in runs),
        "words_median": statistics.median([w for r in runs for w in r["words"]] or [0]),
        "tokens_median": statistics.median(per_run_tokens or [0]),
        "seconds_median": round(statistics.median(per_run_seconds or [0]), 1),
        "llm_seconds_median": round(statistics.median(per_run_llm or [0]), 1),
        "output_tokens_median": statistics.median(
            [sum(c.get("output_tokens") or 0 for c in calls if c["run"] == i) for i in range(len(runs))] or [0]
        ),
        "tokens_by_step": {s: sum(c["tokens"] for c in calls if c["step"] == s) // max(len(runs), 1) for s in steps},
    }  # fmt: skip


def compare(baseline: dict, current: dict) -> tuple[bool, list[str]]:
    """变差才算失败：标黄比例、重复比例升了，第一次就干净的比例降了，或出现了 planner 回退 / 节出错。"""
    lines, ok = [], True
    for key, tol in TOLERANCE.items():
        old, new = baseline.get(key), current.get(key)
        if old is None or new is None:
            continue
        worse = new < old - tol if key == "first_pass_clean" else new > old + tol
        lines.append(f"{key}: {old} -> {new}" + ("  WORSE" if worse else ""))
        ok = ok and not worse
    for key in ("planner_fallbacks", "section_errors", "summary_errors"):
        if current[key] > baseline.get(key, 0):
            lines.append(f"{key}: {baseline.get(key, 0)} -> {current[key]}  WORSE")
            ok = False
    return ok, lines


def run_once(db: Path, datapoint: int, llm: Recorder, run: int, show: bool) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "eval.db"
        shutil.copy(db, copy)  # 只读：在副本上跑
        engine = make_engine(f"sqlite:///{copy}")
        try:
            llm.run = run
            graph = report.build_graph(llm, lambda: Session(engine), InMemorySaver())
            t = time.perf_counter()
            report.start(graph, datapoint)
            outline = report.snapshot(graph, datapoint, False)["outline"]
            report.approve(
                graph, datapoint, outline
            )  # 研究员不改大纲：评估的是 Agent 自己
            snap = report.snapshot(graph, datapoint, False)
            values = graph.get_state(report.config(datapoint)).values
            overview = values["data"].get("overview", {})
            seconds = time.perf_counter() - t
        finally:
            engine.dispose()
    headline = {round(n, 6) for n in numbers(json.dumps(overview))}
    scored = score_run(snap, headline) | {"seconds": round(seconds, 1)}
    print(
        f"  run {run + 1}: {scored['sections']} sections ({snap['planned_by']}), "
        f"{scored['flagged']}/{scored['numbers']} numbers flagged, "
        f"{scored['repeated_numbers']}/{scored['distinct_numbers']} repeated across sections "
        f"({scored['repeated_detail_numbers']}/{scored['distinct_detail']} without the headline numbers), "
        f"{scored['tables']} tables"
    )
    for sec in snap["sections"]:
        if sec.get("error"):
            print(f"    section '{sec['title']}' failed: {sec['error']}")
    # 余额不足 / key 失效：后面每一节都会失败，结果没有意义 → 立刻停下（12/23 余额用完后又跑了十几份空报告）
    fatal = [
        sec["error"]
        for sec in snap["sections"]
        if sec.get("error") and ("402" in sec["error"] or "401" in sec["error"])
    ]
    if fatal:
        llm.save()
        sys.exit(
            f"Stopped: the LLM account cannot be used ({fatal[0][:120]}). Top up or fix the key, then run again; "
            "answers so far are cached."
        )
    if show:
        for s in snap["sections"]:
            print(
                f"\n  ## {s['title']}  flags={s['flags']} "
                f"rewritten={s['rewritten']}\n  {s['text'] or s['error']}"
            )
    return scored


def parse_study(text: str) -> tuple[Path, int]:
    """data/demo.db#1 → (路径, 研究编号)。"""
    db, _, dp = text.partition("#")
    return ROOT / db, int(dp or 1)


def load_baseline() -> dict[str, dict]:
    """基线按研究存（12/21 起）；旧格式是一份演示研究的汇总。"""
    if not BASELINE.exists():
        return {}
    old = json.loads(BASELINE.read_text(encoding="utf-8"))
    return old.get("studies", {"demo.db#1": old})


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--study", action="append",
                    help="database#study, repeatable (default data/demo.db#1); "
                         "e.g. --study data/demo.db#1 --study data/app.db#4")  # fmt: skip
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--variant", choices=["full", "no-others", "no-thinking", "thinking-on"], default="full",
                    help="no-others: writers are not told what the other sections cover (the first version); "
                         "no-thinking: writer and editor draft with DeepSeek's thinking mode off; "
                         "thinking-on: thinking mode on throughout, whatever .env says")  # fmt: skip
    ap.add_argument(
        "--publish",
        action="store_true",
        help="write the demo study's result to docs/evaluation/report_draft.json (AI evaluation page)",
    )
    ap.add_argument("--fresh", action="store_true")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--update-baseline", action="store_true")
    args = ap.parse_args()

    studies = [parse_study(x) for x in (args.study or ["data/demo.db#1"])]
    for db, _ in studies:
        if not db.exists():
            sys.exit(f"{db} not found.")
    if args.variant == "no-others":
        report.others_of = lambda outline, index: []  # 对照组：不告诉别的节写什么
    if (
        args.variant == "no-thinking"
    ):  # 只是这一次运行：和 .env 里设 REPORT_LLM_EXTRA_BODY 一样
        os.environ["REPORT_LLM_EXTRA_BODY"] = json.dumps(
            {"thinking": {"type": "disabled"}}
        )
    if args.variant == "thinking-on":  # 只是这一次运行：不管 .env，一直开着思考模式
        os.environ["REPORT_LLM_EXTRA_BODY"] = ""
    llm = Recorder(llm_from_env(fallback=False), CACHE, fresh=args.fresh)
    results: dict[str, dict] = {}
    try:
        for db, dp in studies:
            key = f"{db.name}#{dp}"
            print(f"{key}, {args.runs} runs, variant {args.variant}, model {llm.model}")
            llm.calls = []  # 每份研究单独统计 token / 耗时
            runs = [run_once(db, dp, llm, i, args.show) for i in range(args.runs)]
            results[key] = summarize(runs, llm.calls) | {
                "variant": args.variant, "model": llm.model,
                "date": datetime.now(UTC).date().isoformat(),
            }  # fmt: skip
    finally:
        llm.save()
    print(f"\n{llm.hits} answers from cache")
    print(json.dumps(results, indent=1))
    OUT.mkdir(exist_ok=True)
    (OUT / f"report_eval_{args.variant}.json").write_text(
        json.dumps(results, indent=1) + "\n", encoding="utf-8"
    )

    if args.publish:
        out = publish(results, args.variant)
        print(
            f"published to {PUBLISHED}"
            if out
            else f"--publish needs a {PUBLIC_DB} study"
        )
    if args.update_baseline:
        saved = load_baseline() | results  # 只更新这次跑的研究
        BASELINE.write_text(
            json.dumps({"studies": saved}, indent=1) + "\n", encoding="utf-8"
        )
        print(f"baseline saved: {BASELINE}")
    elif args.check:
        baseline, ok = load_baseline(), True
        for key, current in results.items():
            if key not in baseline:
                print(f"  {key}: no baseline yet: run --update-baseline first")
                ok = False
                continue
            good, lines = compare(baseline[key], current)
            ok = ok and good
            for line in lines:
                print(f"  {key}: {line}")
        print("  PASSED" if ok else "  FAILED")
        if not ok:
            sys.exit(1)


if __name__ == "__main__":
    main()
