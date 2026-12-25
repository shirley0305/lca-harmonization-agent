"""LoRA 微调对照实验 第 3 步：在测试合同上比较 本地小模型（不微调 / LoRA 微调）和 DeepSeek（12/26）。

只在 Apple 芯片的 Mac 上跑（MLX）。DeepSeek 不重新调用：用 outputs/classification_eval.csv 里已有的逐条结果，
取测试合同里同样的活动来比（同一批题）。

用法（先跑 prepare_data.py 和训练，见 scripts/lora/README.md）：
  uv run --with mlx-lm scripts/lora/evaluate.py                         # 不微调的小模型
  uv run --with mlx-lm scripts/lora/evaluate.py --adapter outputs/lora_adapter
  加 --publish：把汇总数字写进 docs/evaluation/lora.json（只有准确率和耗时，可以公开）
"""

import argparse
import csv
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from prepare_data import OUT, SYSTEM, user_text

DEFAULT_MODEL = "mlx-community/Qwen2.5-1.5B-Instruct-4bit"
DEEPSEEK = ROOT / "outputs" / "classification_eval.csv"
PUBLIC = ROOT / "docs" / "evaluation" / "lora.json"


def parse_answer(text: str) -> tuple[str | None, str | None]:
    """从模型的回答里取 tier1 / scope；不是合法 JSON 就当答错（小模型常多写一句话，先找第一个 {...}）。"""
    m = re.search(r"\{.*?\}", text, re.DOTALL)
    if not m:
        return None, None
    try:
        d = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None, None
    return d.get("tier1"), d.get("scope")


def score(rows: list[dict]) -> dict:
    """rows: {tier1, scope, pred_tier1, pred_scope, unseen}。报 Tier 1、范围、两个都对，以及没见过的活动。"""

    def rate(rs: list[dict], ok) -> float | None:
        return round(sum(1 for r in rs if ok(r)) / len(rs), 3) if rs else None

    both = lambda r: r["pred_tier1"] == r["tier1"] and r["pred_scope"] == r["scope"]
    unseen = [r for r in rows if r.get("unseen")]
    return {
        "n": len(rows),
        "tier1": rate(rows, lambda r: r["pred_tier1"] == r["tier1"]),
        "scope": rate(rows, lambda r: r["pred_scope"] == r["scope"]),
        "both": rate(rows, both),
        "unseen_n": len(unseen),
        "unseen_both": rate(unseen, both),
        "invalid": sum(1 for r in rows if r["pred_tier1"] is None),
    }


def deepseek_rows(cases: list[dict]) -> list[dict]:
    """测试题在 DeepSeek 评估结果里的那几条（按 活动、单位、阶段、方向 对上）。"""
    if not DEEPSEEK.exists():
        return []
    found = {}
    for r in csv.DictReader(DEEPSEEK.open(encoding="utf-8")):
        found[
            (r["activity"].strip(), r["unit"], r["stage"], r["flow_type"] or None)
        ] = r
    out = []
    for c in cases:
        r = found.get((c["activity"], c["unit"], c["stage"], c["flow_type"]))
        if r:
            out.append(
                {**c, "pred_tier1": r["agent_tier1"], "pred_scope": r["agent_scope"]}
            )
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument(
        "--adapter",
        help="LoRA adapter folder from mlx_lm.lora (leave out = the model as it is)",
    )
    ap.add_argument("--publish", action="store_true")
    args = ap.parse_args()

    from mlx_lm import generate, load  # 只在 Apple 芯片上能装

    cases = json.loads((OUT / "test_cases.json").read_text("utf-8"))
    model, tokenizer = load(args.model, adapter_path=args.adapter)
    rows, started = [], time.time()
    for n, c in enumerate(cases, 1):
        messages = [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": user_text(c)},
        ]
        prompt = tokenizer.apply_chat_template(
            messages, add_generation_prompt=True, tokenize=False
        )
        tier1, scope = parse_answer(
            generate(model, tokenizer, prompt=prompt, max_tokens=40)
        )
        rows.append({**c, "pred_tier1": tier1, "pred_scope": scope})
        if n % 50 == 0:
            print(f"  {n}/{len(cases)}", flush=True)
    seconds = time.time() - started

    label = f"{args.model}" + (" + LoRA" if args.adapter else "")
    result = {
        "model": label,
        **score(rows),
        "seconds_per_activity": round(seconds / len(cases), 3),
    }
    ds = deepseek_rows(cases)
    baseline = (
        {"model": "DeepSeek (system, cached evaluation)", **score(ds)} if ds else None
    )
    for r in (result, baseline):
        if r:
            unseen = f"{r['unseen_both']:.1%}" if r["unseen_both"] is not None else "-"
            print(f"{r['model']:55s} n={r['n']:3d}  tier1 {r['tier1']:.1%}  scope {r['scope']:.1%}  "
                  f"both {r['both']:.1%}  unseen both {unseen} (n={r['unseen_n']})  invalid {r['invalid']}")  # fmt: skip
    print(
        f"local model: {result['seconds_per_activity']} s per activity on this Mac, no API cost"
    )

    out = ROOT / "outputs" / "lora_eval.json"
    previous = json.loads(out.read_text("utf-8")) if out.exists() else {}
    previous[label] = result
    if baseline:
        previous["deepseek"] = baseline
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(previous, indent=1), "utf-8")
    if args.publish:
        PUBLIC.write_text(json.dumps(previous, indent=2) + "\n", "utf-8")
        print(f"Wrote {PUBLIC.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
