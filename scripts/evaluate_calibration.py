"""置信度校准（12/20）：模型说“90% 有把握”的时候，是不是真的大约 90% 是对的？

为什么要做：审核页按置信度 0.9 区分“比较可信 / 要细看”，以后的审核分流也要按置信度定阈值。
如果模型的置信度不可信（说 0.95 却只有一半对），按它分流就会把错的放过去。
所以要用答案已知的评估集检查一次：把第 1 名按置信度分组，看每组实际的 Top-1 准确率。

不调用 LLM、不花钱：读匹配评估已经写好的逐条结果（outputs/matching_eval_<模型>.csv，
由 evaluate_matching.py / compare_models.py 生成，里面有活动名，是私有文件）。
输出只有汇总数字（每组条数、平均置信度、准确率），没有活动名、没有客户信息，可以进仓库：
docs/evaluation/calibration.json。

指标（都只用第 1 名、只算 Agent 给出了第 1 名的活动）：
- 分组表（reliability diagram 的数据）：每组 平均置信度 vs 实际准确率，带 Wilson 95% 区间（条数少时区间宽，别过度解读）
- ECE（expected calibration error）：各组 |准确率 − 平均置信度| 按条数加权平均；0 = 完全校准
- Brier 分数：(置信度 − 对错)² 的平均；越小越好
- AUROC：随便拿一个对的、一个错的，对的那个置信度更高的概率；0.5 = 置信度和对错无关，1 = 完全分开
- 阈值表：置信度 ≥ t 的建议占多少（可以“快速确认”的比例）、其中多少是对的；
  并找出“准确率 ≥ 目标（默认 90%）”的最低阈值，给审核分流用

用法：
  uv run scripts/evaluate_calibration.py                       # 默认：deepseek、openai、qwen 三个文件（有哪个算哪个）
  uv run scripts/evaluate_calibration.py --runs deepseek=outputs/matching_eval.csv --target 0.95
"""

import argparse
import csv
import itertools
import json
import math
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "outputs"
RESULT = ROOT / "docs" / "evaluation" / "calibration.json"
DEFAULT_RUNS = {
    m: OUT / f"matching_eval_{m}.csv" for m in ("deepseek", "openai", "qwen")
}
# 分组边界：低分段条数少，合成一组；高分段是审核阈值所在，分细一点
EDGES = [0.0, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95, 1.0001]
THRESHOLDS = [0.5, 0.6, 0.7, 0.75, 0.8, 0.85, 0.88, 0.9, 0.92, 0.95, 0.97]


def read_points(path: Path) -> list[tuple[float, bool]]:
    """(第 1 名的置信度, 第 1 名是否和专家一致)；请求失败、没有第 1 名的跳过。"""
    points = []
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r.get("failed") == "True" or not r.get("confidence_1"):
                continue
            points.append((float(r["confidence_1"]), r["top1"] == "True"))
    return points


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """二项比例的 Wilson 95% 区间（n 小或比例接近 0 / 1 时比“± 1.96 标准误”可靠）。"""
    if n == 0:
        return 0.0, 0.0
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def auroc(points: list[tuple[float, bool]]) -> float | None:
    """Mann–Whitney 写法：对的置信度高于错的（并列算一半）的比例。"""
    right = [c for c, ok in points if ok]
    wrong = [c for c, ok in points if not ok]
    if not right or not wrong:
        return None
    wins = sum((r > w) + 0.5 * (r == w) for r in right for w in wrong)
    return wins / (len(right) * len(wrong))


def calibrate(points: list[tuple[float, bool]], target: float = 0.9) -> dict:
    n = len(points)
    bins = []
    ece = 0.0
    for lo, hi in itertools.pairwise(EDGES):
        group = [(c, ok) for c, ok in points if lo <= c < hi]
        if not group:
            continue
        k = sum(ok for _, ok in group)
        conf = sum(c for c, _ in group) / len(group)
        acc = k / len(group)
        ece += len(group) / n * abs(acc - conf)
        low, high = wilson(k, len(group))
        bins.append({
            "range": [lo, min(hi, 1.0)],
            "n": len(group),
            "mean_confidence": round(conf, 3),
            "accuracy": round(acc, 3),
            "ci95": [round(low, 3), round(high, 3)],
        })  # fmt: skip
    thresholds = []
    for t in THRESHOLDS:
        above = [ok for c, ok in points if c >= t]
        k = sum(above)
        low, high = wilson(k, len(above))
        thresholds.append({
            "threshold": t,
            "share": round(len(above) / n, 3) if n else 0.0,
            "n": len(above),
            "accuracy": round(k / len(above), 3) if above else None,
            "ci95": [round(low, 3), round(high, 3)] if above else None,
        })  # fmt: skip
    meeting = [
        row
        for row in thresholds
        if row["accuracy"] is not None and row["accuracy"] >= target
    ]
    roc = auroc(points)
    return {
        "activities": n,
        "top1_accuracy": round(sum(ok for _, ok in points) / n, 3) if n else None,
        "mean_confidence": round(sum(c for c, _ in points) / n, 3) if n else None,
        "ece": round(ece, 3),
        "brier": round(sum((c - ok) ** 2 for c, ok in points) / n, 3) if n else None,
        "auroc": round(roc, 3) if roc is not None else None,
        "bins": bins,
        "thresholds": thresholds,
        "target": target,
        # 准确率达到目标的最低阈值（越低 = 能快速确认的越多）；一个都达不到为 None
        "lowest_threshold_meeting_target": meeting[0]["threshold"] if meeting else None,
    }


def print_report(model: str, r: dict) -> None:
    print(f"\n{model}: {r['activities']} first picks, Top-1 {r['top1_accuracy']:.1%}, "
          f"mean confidence {r['mean_confidence']:.1%}")  # fmt: skip
    print(f"  ECE {r['ece']:.3f}   Brier {r['brier']:.3f}   AUROC {r['auroc']}")
    print("  confidence      n   mean conf  accuracy  (95% CI)")
    for b in r["bins"]:
        lo, hi = b["range"]
        print(f"  {lo:.2f}–{hi:.2f}  {b['n']:5d}   {b['mean_confidence']:7.1%}  {b['accuracy']:7.1%}"
              f"  ({b['ci95'][0]:.0%}–{b['ci95'][1]:.0%})")  # fmt: skip
    print("  threshold  share  accuracy")
    for t in r["thresholds"]:
        if t["n"]:
            print(
                f"  ≥ {t['threshold']:.2f}    {t['share']:5.1%}  {t['accuracy']:6.1%}"
            )
    best = r["lowest_threshold_meeting_target"]
    print(
        f"  lowest threshold with accuracy ≥ {r['target']:.0%}: {best if best is not None else 'none'}"
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--runs", nargs="*", help="model=path（默认三个模型对比的结果文件）"
    )
    ap.add_argument(
        "--target", type=float, default=0.9, help="审核分流想要的准确率（默认 0.9）"
    )
    ap.add_argument("--out", type=Path, default=RESULT)
    args = ap.parse_args()
    runs = (
        {k: Path(v) for k, v in (item.split("=", 1) for item in args.runs)}
        if args.runs
        else {m: p for m, p in DEFAULT_RUNS.items() if p.exists()}
    )
    if not runs:
        raise SystemExit(
            "No result files found: run evaluate_matching.py / compare_models.py first."
        )
    results = {}
    for model, path in runs.items():
        results[model] = calibrate(read_points(path), args.target)
        print_report(model, results[model])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(
            {"date": datetime.now(UTC).date().isoformat(), "source": "matching evaluation, 362 activities",
             "models": results},
            indent=1,
        ) + "\n",
        encoding="utf-8",
    )  # fmt: skip
    print(
        f"\nsaved: {args.out.relative_to(ROOT) if args.out.is_relative_to(ROOT) else args.out}"
    )


if __name__ == "__main__":
    main()
