"""badcase 自动归因（12/20）：把匹配评估里答错的活动按“错在哪一步”自动分类，再按行业、单位、方向拆开。

为什么要做：只看 Top-1 67% 不知道下一步该改哪里。错误出在不同环节，改法完全不同：
- 检索没找到专家的因子（retrieval_miss）→ 改检索：同义词、查询扩展、名额
- 找到了却没排进前 3（ranked_out）→ 改排序 prompt / 给模型更多信息
- 在前 3 但不是第 1（near_miss）→ 研究员在审核页点一下就能改；也是纠错记忆最能帮上的
- Agent 说“没有合适因子”（declined）→ 看是不是候选里真的没有
- 另外单独数“高置信度却错了”（confident_wrong，置信度 ≥ 0.9）：最危险的一类，研究员最可能直接接受
三个模型都错的活动（hard_for_all_models）多半是专家惯例或活动信息不足，换模型也没用。

不调用 LLM、不花钱：读 evaluate_matching.py / compare_models.py 写好的逐条结果（outputs/matching_eval_<模型>.csv）
和干净数据集里活动的行业、单位、方向（data/private/activities.csv）。这些是私有文件；
输出 docs/evaluation/badcases.json 只有各类的条数和比例，没有活动名、没有活动编号、没有客户信息，可以进仓库。
（10/21 那次手工看过每条错题，原因分成“专家惯例 / 同一因子不同写法 / 信息不足 / 真选错”，那需要人看，这里不做。）

用法：
  uv run scripts/analyze_badcases.py                 # 默认用 deepseek 的结果，另外两个模型（如果有）只用来找“都错”的
  uv run scripts/analyze_badcases.py --main openai
"""

import argparse
import csv
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "outputs"
DATA = ROOT / "data" / "private"
RESULT = ROOT / "docs" / "evaluation" / "badcases.json"
MODELS = ("deepseek", "openai", "qwen")
CAUSES = ("retrieval_miss", "ranked_out", "near_miss", "declined")
CONFIDENT = 0.9  # 审核页的“比较可信”门槛


def read(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def cause(r: dict) -> str | None:
    """答错的原因（按流水线的环节）；Top-1 对了或请求失败返回 None。"""
    if r["failed"] == "True" or r["top1"] == "True":
        return None
    if r["no_suitable"] == "True":
        return "declined"
    if r["retrieved"] != "True":
        return "retrieval_miss"
    return "near_miss" if r["top3"] == "True" else "ranked_out"


def unit_family(unit: str) -> str:
    """单位粗分成几类（专家表里写法很乱：kWh / kwh、带空格、#REF!）。"""
    u = unit.strip().lower().replace(" ", "")
    if u in ("kwh", "wh", "mj"):
        return "energy"
    if u in ("kg", "g", "t", "tonne"):
        return "mass"
    if "km" in u:
        return "transport"
    if u in ("unit", "piece", "pieces", "scans"):
        return "count"
    if u in ("usd", "sgd"):
        return "money"
    if u in ("h",):
        return "time"
    if u in ("m3", "l", "m"):
        return "volume_or_length"
    return "missing_or_unclear"


def direction(io: str) -> str:
    io = io.strip().lower()
    return io if io in ("input", "output") else "not_given"


def share(part: int, whole: int) -> float | None:
    return (
        round(part / whole, 4) if whole else None
    )  # 4 位：页面四舍五入到整数百分比时不差一点（65/66 = 98.5%）


def group_table(rows: list[dict], key) -> dict:
    """每组：活动数、Top-1 准确率、各原因条数。一个活动可以属于几组（如同时出现在两个行业）。"""
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        for g in key(r):
            groups[g].append(r)
    table = {}
    for g, rs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        counted = [r for r in rs if r["failed"] != "True"]
        causes = Counter(cause(r) for r in counted)
        table[g] = {
            "activities": len(counted),
            "top1_accuracy": share(
                sum(r["top1"] == "True" for r in counted), len(counted)
            ),
            **{c: causes.get(c, 0) for c in CAUSES},
        }
    return table


def analyse(
    main: list[dict], others: dict[str, list[dict]], meta: dict[str, dict]
) -> dict:
    rows = [r for r in main if r["failed"] != "True"]
    wrong = [r for r in rows if cause(r)]
    causes = Counter(cause(r) for r in wrong)
    confident_wrong = [
        r for r in wrong if r["confidence_1"] and float(r["confidence_1"]) >= CONFIDENT
    ]
    confident = [
        r for r in rows if r["confidence_1"] and float(r["confidence_1"]) >= CONFIDENT
    ]
    result = {
        "activities": len(rows),
        "wrong_top1": len(wrong),
        "causes": {
            c: {
                "n": causes.get(c, 0),
                "share_of_wrong": share(causes.get(c, 0), len(wrong)),
            }
            for c in CAUSES
        },
        "confident_wrong": {
            "threshold": CONFIDENT,
            "n": len(confident_wrong),
            "share_of_confident": share(len(confident_wrong), len(confident)),
            "causes": dict(Counter(cause(r) for r in confident_wrong)),
        },
    }

    def m(r):
        return meta.get(r["activity_id"], {})

    result["by_industry"] = group_table(
        rows, lambda r: (m(r).get("industry") or "unknown").split(";")
    )
    result["by_unit"] = group_table(rows, lambda r: [unit_family(m(r).get("unit", ""))])
    result["by_direction"] = group_table(
        rows, lambda r: [direction(m(r).get("io", ""))]
    )
    if others:
        by_id = {name: {r["activity_id"]: r for r in rs} for name, rs in others.items()}
        hard = [
            r
            for r in wrong
            if all(
                (o := table.get(r["activity_id"])) is not None and o["top1"] != "True"
                for table in by_id.values()
            )
        ]
        result["hard_for_all_models"] = {
            "models": sorted(others),
            "n": len(hard),
            "share_of_wrong": share(len(hard), len(wrong)),
            "causes": dict(Counter(cause(r) for r in hard)),
        }
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--main", default="deepseek", help="分析哪个模型的结果（默认 deepseek）"
    )
    ap.add_argument("--out", type=Path, default=RESULT)
    args = ap.parse_args()
    files = {m: OUT / f"matching_eval_{m}.csv" for m in MODELS}
    if not files.get(args.main, Path()).exists():
        raise SystemExit(
            f"{OUT / f'matching_eval_{args.main}.csv'} not found: run compare_models.py first."
        )
    meta = {r["activity_id"]: r for r in read(DATA / "activities.csv")}
    main_rows = read(files[args.main])
    others = {m: read(p) for m, p in files.items() if m != args.main and p.exists()}
    r = analyse(main_rows, others, meta)

    print(
        f"{args.main}: {r['wrong_top1']} of {r['activities']} first picks differ from the expert"
    )
    for c, v in r["causes"].items():
        print(f"  {c:15s} {v['n']:4d}  {v['share_of_wrong']:.0%}")
    cw = r["confident_wrong"]
    print(
        f"  confidence ≥ {CONFIDENT}: {cw['n']} wrong ({cw['share_of_confident']:.1%} of confident picks) {cw['causes']}"
    )
    if "hard_for_all_models" in r:
        h = r["hard_for_all_models"]
        print(
            f"  wrong for every model ({', '.join([args.main] + h['models'])}): {h['n']} ({h['share_of_wrong']:.0%}) {h['causes']}"
        )
    for name in ("by_industry", "by_unit", "by_direction"):
        print(f"\n{name}:")
        for g, v in r[name].items():
            print(f"  {g:20s} n={v['activities']:4d}  Top-1 {v['top1_accuracy']:.0%}  "
                  + "  ".join(f"{c}={v[c]}" for c in CAUSES))  # fmt: skip
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(
            {"date": datetime.now(UTC).date().isoformat(), "model": args.main, **r},
            indent=1,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"\nsaved: {args.out}")


if __name__ == "__main__":
    main()
