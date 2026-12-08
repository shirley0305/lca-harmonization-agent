"""多模型对比（12/2，求职打磨 ③）：同一套匹配流水线换不同的 LLM，比准确率、失败率、速度和费用。

为什么做：面试常问“为什么选这个模型”。系统的 LLM 本来就可以换（改 .env 三行），这个脚本把“换了会怎样”量化：
- 准确率：同 evaluate_matching.py（362 个活动，严格 Top-1 / Top-3，专家答案）
- 失败：请求失败或回答不合格（流水线重试后仍没有建议）的条数
- 速度：真正发出的请求的平均耗时（缓存里的不算）
- 费用：输入 / 输出 token × 价格（价格自己填，见下面的配置文件）

模型写在配置文件 data/private/compare_models.json（不进仓库；格式见 scripts/compare_models.example.json）：
key 不写在配置里，只写 .env 里变量的名字（api_key_env）；不接受 temperature=0 的模型写 "temperature": null；
服务商自己的参数写 "extra_body"（如千问默认开思考模式，写 {"enable_thinking": false} 关掉，和另外两个模型同一档比）。
注意缓存的 key 只含模型名：改了 extra_body 要用 --fresh 重问。
LLM 回答缓存在 outputs/match_llm_cache.json，按模型分开（缓存的 key 含模型名）：第一次跑一个模型才花钱，
以后重跑不再请求。要量速度和费用，那个模型第一次跑时的数字才算数（脚本会写明有多少来自缓存）。

用法（Mac 上，VM 连不上模型服务）：
  uv run scripts/compare_models.py                       # 配置里的全部模型
  uv run scripts/compare_models.py --models deepseek,qwen
  uv run scripts/compare_models.py --fresh deepseek      # deepseek 重新问一遍（量它的速度和费用；新回答合并进缓存）
"""

import argparse
import csv
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

from dotenv import load_dotenv
from evaluate_matching import (
    DATA,
    OUT,
    CachingLLM,
    match_and_score,
    read_csv,
    score,
)
from sqlalchemy import select

from app.agent.llm import OpenAICompatibleClient
from app.db import SessionLocal
from app.models import EmissionFactor

CONFIG = DATA / "compare_models.json"


class MeteredLLM:
    """包在真实客户端外面：记下每次真正请求的耗时和输入 / 输出 token（缓存命中时不会走到这里）。"""

    def __init__(self, inner: OpenAICompatibleClient):
        self.inner, self.model = inner, inner.model
        self.extra_body = (
            inner.extra_body
        )  # 缓存（CachingLLM）按它区分开 / 关思考的回答
        self.calls, self.seconds = 0, 0.0
        self.prompt_tokens = self.completion_tokens = 0

    def complete_json(self, system: str, user: str) -> tuple[dict, int]:
        start = time.perf_counter()
        try:
            return self.inner.complete_json(system, user)
        finally:
            self.calls += 1
            self.seconds += time.perf_counter() - start
            usage = self.inner.last_usage
            if usage is not None:
                self.prompt_tokens += usage.prompt_tokens or 0
                self.completion_tokens += usage.completion_tokens or 0


def load_models(wanted: list[str] | None) -> list[dict]:
    if not CONFIG.exists():
        sys.exit(
            f"Missing {CONFIG}. Copy scripts/compare_models.example.json there and fill it in."
        )
    models = json.loads(CONFIG.read_text("utf-8"))
    if wanted:
        unknown = set(wanted) - {m["label"] for m in models}
        if unknown:
            sys.exit(f"Not in {CONFIG.name}: {', '.join(sorted(unknown))}")
        models = [m for m in models if m["label"] in wanted]
    return models


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", help="labels from the config, comma-separated")
    ap.add_argument(
        "--fresh",
        default="",
        help="labels whose answers are asked again instead of read from the cache (to measure speed and cost)",
    )
    ap.add_argument(
        "--limit", type=int, help="only the first N activities (a quick try)"
    )
    args = ap.parse_args()
    load_dotenv(ROOT / ".env")
    models = load_models(args.models.split(",") if args.models else None)

    acts = read_csv("activities.csv")[: args.limit]
    answers = {
        r["activity_id"]: r["expert_factor_ids"].split(";")
        for r in read_csv("answers.csv")
    }
    alias = {
        fid: g["group"]
        for g in read_csv("factor_aliases.csv")
        for fid in g["factor_ids"].split(";")
    }
    with SessionLocal() as session:
        names = {
            c: n
            for c, n in session.execute(
                select(EmissionFactor.code, EmissionFactor.name)
            )
        }

    def identity(code: str) -> str:
        return (
            "E:" + names.get(code, code)
            if code.startswith("E")
            else "G:" + alias.get(code, code)
        )

    truth = {
        a["activity_id"]: {identity(c) for c in answers[a["activity_id"]]} for a in acts
    }
    n = len(acts)
    summary = []
    for m in models:
        key = os.getenv(m["api_key_env"])
        if not key:
            print(f"- {m['label']}: skipped ({m['api_key_env']} is not set in .env)")
            continue
        meter = MeteredLLM(
            OpenAICompatibleClient(
                m["base_url"],
                key,
                m["model"],
                m.get("temperature", 0),
                m.get("extra_body"),
            )
        )
        llm = CachingLLM(
            meter,
            OUT / "match_llm_cache.json",
            fresh=m["label"] in args.fresh.split(","),
        )
        print(f"- {m['label']} ({m['model']}): matching {n} activities …", flush=True)
        start = time.perf_counter()
        try:
            rows, result = match_and_score(acts, llm, truth, identity, names, answers)
        finally:
            llm.save()
        wall = time.perf_counter() - start
        answered, top1, top3, failed = score(rows)
        cost = (
            meter.prompt_tokens * m["price_input_per_million"]
            + meter.completion_tokens * m["price_output_per_million"]
        ) / 1e6
        summary.append(
            {
                "label": m["label"],
                "model": m["model"],
                "activities": n,
                "top1": f"{top1 / answered:.1%}" if answered else "-",
                "top3": f"{top3 / answered:.1%}" if answered else "-",
                "failed": failed,
                "no_suitable": result.no_suitable,
                "requests_sent": meter.calls,
                "answers_from_cache": llm.hits,
                "avg_seconds_per_request": round(meter.seconds / meter.calls, 1)
                if meter.calls
                else "",
                "wall_seconds": round(wall),
                "input_tokens": meter.prompt_tokens,
                "output_tokens": meter.completion_tokens,
                "cost": round(cost, 3),
                "currency": m.get("currency", "USD"),
            }
        )
        with open(
            OUT / f"matching_eval_{m['label']}.csv", "w", newline="", encoding="utf-8"
        ) as f:
            w = csv.DictWriter(f, list(rows[0]))
            w.writeheader()
            w.writerows(rows)

    if not summary:
        return
    with open(OUT / "model_comparison.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(summary[0]))
        w.writeheader()
        w.writerows(summary)
    print(
        f"\n{'model':14s} {'Top-1':>7s} {'Top-3':>7s} {'failed':>7s} "
        f"{'sent':>6s} {'cached':>7s} {'s/req':>6s} {'cost':>9s}"
    )
    for s in summary:
        print(
            f"{s['label']:14s} {s['top1']:>7s} {s['top3']:>7s} {s['failed']:>7d} "
            f"{s['requests_sent']:>6d} {s['answers_from_cache']:>7d} "
            f"{s['avg_seconds_per_request']!s:>6s} {s['cost']:>6.3f} {s['currency']}"
        )
    print(
        "\nSpeed and cost count only requests actually sent; a model whose answers all came "
        "from the cache shows 0. Details: outputs/model_comparison.csv, outputs/matching_eval_<label>.csv"
    )


if __name__ == "__main__":
    main()
