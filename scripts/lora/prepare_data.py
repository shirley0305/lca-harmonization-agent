"""LoRA 微调对照实验 第 1 步：把专家的活动分类答案做成训练 / 验证 / 测试数据（12/26，提升计划 11）。

问题：活动分类现在问 DeepSeek（Tier 1 + 范围，评估 95%）。一个在 Mac 上本地跑的小模型（1.5B），
用专家的答案做 LoRA 微调后，能不能接近？——能的话数据不用发出去、不花钱、可以离线。

公平的切分：**按合同分**，不是按行随机分。同一份合同里的活动高度相似（甚至一字不差），随机分的话测试题
在训练里“见过原题”，分数虚高。这里 26 份合同里按行业各留约 1/4 做测试、每个行业 1 份做验证，其余训练。
测试集另外报“没见过的活动”（活动名在训练里没出现过）的准确率——这才是新合同真正会遇到的情况。

输入：data/private/category_answers.csv（scripts/build_category_answers.py 生成）
输出：data/private/lora/{train,valid,test}.jsonl（mlx-lm 的 chat 格式）、split.json（哪份合同在哪一组）
      都在 data/private/ 里：活动名来自真实合同，**不进 Git、不公开**（发给模型前已像系统一样脱敏）

用法：uv run scripts/lora/prepare_data.py
"""

import csv
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.agent.classify import SCOPE_LABELS, TIER1
from app.agent.scrub import scrub

ANSWERS = ROOT / "data" / "private" / "category_answers.csv"
OUT = ROOT / "data" / "private" / "lora"
SEED = 12  # 固定：每次切分一样，结果可复现

# 一条一条地问（小模型一次分 30 条容易乱）；提示比系统的短，只留类别定义
SYSTEM = f"""You classify one activity of a life cycle assessment (LCA) for a service company in Singapore.
tier1 is one of: {", ".join(TIER1)}.
- Materials and equipment: goods, consumables and equipment bought or used (devices, uniforms, chemicals, paper, water).
- Electricity: electricity used to run equipment or premises.
- Waste: waste, wastewater and end-of-life treatment.
- Transport: moving people or goods, including vehicle fuel and employee commuting.
scope is one of: {", ".join(SCOPE_LABELS)} (office = office and administration; service = delivering the service on site;
commute = employees travelling between home and work, only with Transport).
Answer with JSON only: {{"tier1": "...", "scope": "..."}}"""


def key(r: dict) -> tuple:
    return (r["activity"].strip(), r["unit"], r["stage"], r["flow_type"] or None)


def split_contracts(rows: list[dict], seed: int = SEED) -> dict[str, str]:
    """合同 → train / valid / test。每个行业：约 1/4 测试（至少 1 份）、1 份验证，其余训练。"""
    by_industry: dict[str, list[str]] = defaultdict(list)
    for r in rows:
        if r["source_file"] not in by_industry[r["industry"]]:
            by_industry[r["industry"]].append(r["source_file"])
    rng = random.Random(seed)
    groups: dict[str, str] = {}
    for industry in sorted(by_industry):
        files = sorted(by_industry[industry])
        rng.shuffle(files)
        n_test = max(1, round(len(files) / 4))
        n_valid = 1 if len(files) - n_test >= 2 else 0
        for i, f in enumerate(files):
            groups[f] = (
                "test" if i < n_test else "valid" if i < n_test + n_valid else "train"
            )
    return groups


def cases(rows: list[dict]) -> list[dict]:
    """同一组里同样的（活动, 单位, 阶段, 方向）只留一条，答案取专家最常用的（同 evaluate_classification.py）。"""
    votes: dict[tuple, Counter] = defaultdict(Counter)
    for r in rows:
        votes[key(r)][(r["tier1"], r["scope"])] += 1
    out = []
    for (activity, unit, stage, flow_type), counter in votes.items():
        (tier1, scope), _ = counter.most_common(1)[0]
        out.append({"activity": activity, "unit": unit, "stage": stage, "flow_type": flow_type,
                    "tier1": tier1, "scope": scope})  # fmt: skip
    return out


def user_text(c: dict) -> str:
    row = {
        "activity": scrub(c["activity"]),
        "unit": c["unit"],
        "stage": c["stage"],
        "flow_type": c["flow_type"],
    }
    return json.dumps(row, ensure_ascii=False)


def example(c: dict) -> dict:
    return {
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": user_text(c)},
            {
                "role": "assistant",
                "content": json.dumps({"tier1": c["tier1"], "scope": c["scope"]}),
            },
        ]
    }


def main() -> None:
    rows = [
        r
        for r in csv.DictReader(ANSWERS.open(encoding="utf-8"))
        if r["tier1"] in TIER1 and r["scope"] in SCOPE_LABELS
    ]
    groups = split_contracts(rows)
    OUT.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    counts = {}
    for name in ("train", "valid", "test"):
        part = cases([r for r in rows if groups[r["source_file"]] == name])
        if name == "train":
            seen = {c["activity"].lower() for c in part}
        if name == "test":  # 测试集记下哪些活动名训练里没出现过
            for c in part:
                c["unseen"] = c["activity"].lower() not in seen
        with (OUT / f"{name}.jsonl").open("w", encoding="utf-8") as f:
            for c in part:
                f.write(json.dumps(example(c), ensure_ascii=False) + "\n")
        if name == "test":
            (OUT / "test_cases.json").write_text(
                json.dumps(part, ensure_ascii=False, indent=1), "utf-8"
            )
        counts[name] = len(part)
    (OUT / "split.json").write_text(
        json.dumps({"seed": SEED, "contracts": groups}, indent=1), "utf-8"
    )
    unseen = sum(
        1
        for c in json.loads((OUT / "test_cases.json").read_text("utf-8"))
        if c["unseen"]
    )
    n = Counter(groups.values())
    print(f"contracts: train {n['train']}, valid {n['valid']}, test {n['test']}")
    print(
        f"activities: train {counts['train']}, valid {counts['valid']}, test {counts['test']} ({unseen} not seen in training)"
    )
    print(f"written to {OUT.relative_to(ROOT)}/ (private: not in Git)")


if __name__ == "__main__":
    main()
