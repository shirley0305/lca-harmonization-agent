"""评估活动分类：用专家在 Hotspot sheet 标的类别当答案，跑一遍和系统里完全相同的分类流水线。

用法（先运行 scripts/build_category_answers.py 生成答案）：
  uv run scripts/evaluate_classification.py                 # 用 .env 里的 LLM，全部活动
  uv run scripts/evaluate_classification.py --limit 40      # 只跑前 40 条（先试一下）
  uv run scripts/evaluate_classification.py --dry-run       # 不调用 LLM（假 LLM 全答同一类），只检查流程

做法：同一个“活动名 + 单位 + 阶段 + 输入/输出”只算一条（多份合同重复的不重复计分），答案取专家最常用的那个；
把这些活动放进一个内存数据库里的 datapoint，调用 run_classification（= 系统里的 LangGraph 流水线），
再和答案比：Tier 1 准确率、范围准确率、两个都对（= Tier 2）准确率；逐条结果写到 outputs/classification_eval.csv。
"""

import argparse
import csv
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.agent.classify import SCOPE_LABELS  # noqa: E402
from app.agent.graph import run_classification  # noqa: E402
from app.agent.llm import FakeLLM, llm_from_env  # noqa: E402
from app.db import Base, make_engine  # noqa: E402
from app.models import Activity, Datapoint, Project  # noqa: E402
from app.units import standardize  # noqa: E402

LABEL_TO_SCOPE = {v: k for k, v in SCOPE_LABELS.items()}


def load_cases(path: Path) -> list[dict]:
    votes: dict[tuple, Counter] = defaultdict(Counter)
    for r in csv.DictReader(path.open(encoding="utf-8")):
        key = (r["activity"].strip(), r["unit"], r["stage"], r["flow_type"] or None)
        votes[key][(r["tier1"], r["scope"])] += 1
    cases = []
    for (activity, unit, stage, flow_type), counter in votes.items():
        (tier1, scope), _ = counter.most_common(1)[0]
        cases.append(
            {
                "activity": activity,
                "unit": unit,
                "stage": stage,
                "flow_type": flow_type,
                "tier1": tier1,
                "scope": scope,
            }
        )
    return cases


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--answers", default=str(ROOT / "data/private/category_answers.csv")
    )
    ap.add_argument("--out", default=str(ROOT / "outputs/classification_eval.csv"))
    ap.add_argument("--limit", type=int)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    cases = load_cases(Path(args.answers))[: args.limit]
    if args.dry_run:
        llm = FakeLLM(
            lambda s, u: {
                "results": [
                    {"id": i, "tier1": "Materials and equipment", "scope": "service"}
                    for i in range(1, 1000)
                ]
            }
        )
    else:
        llm = llm_from_env(fallback=False)

    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        dp = Datapoint(project=Project(name="eval"), name="eval")
        session.add(dp)
        session.flush()
        for c in cases:
            std_quantity, std_unit = standardize(1.0, c["unit"])
            c["activity_row"] = Activity(
                datapoint_id=dp.id,
                raw_name=c["activity"],
                name_scrubbed=c["activity"],
                unit=c["unit"],
                std_unit=std_unit,
                stage=c["stage"],
                flow_type=c["flow_type"],
            )
            session.add(c["activity_row"])
        session.flush()
        result = run_classification(session, dp.id, llm)
        got = {a.id: a.category for a in session.scalars(select(Activity))}

    rows, ok_t1, ok_scope, ok_both = [], 0, 0, 0
    for c in cases:
        category = got[c["activity_row"].id]
        tier1, scope = None, None
        if category:
            tier1, label = category[:-1].split(" (", 1)
            scope = LABEL_TO_SCOPE[label]
        ok_t1 += tier1 == c["tier1"]
        ok_scope += scope == c["scope"]
        ok_both += tier1 == c["tier1"] and scope == c["scope"]
        rows.append(
            {
                "activity": c["activity"],
                "unit": c["unit"],
                "stage": c["stage"],
                "flow_type": c["flow_type"],
                "expert_tier1": c["tier1"],
                "expert_scope": c["scope"],
                "agent_tier1": tier1,
                "agent_scope": scope,
                "correct": tier1 == c["tier1"] and scope == c["scope"],
            }
        )

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    n = len(cases)
    print(
        f"model {llm.model}: {n} activities ({result.llm_requests_items} asked), {result.tokens} tokens"
    )
    print(f"unclassified: {result.unclassified}; errors: {len(result.errors)}")
    print(f"Tier 1 accuracy: {ok_t1}/{n} = {ok_t1 / n:.0%}")
    print(f"scope accuracy:  {ok_scope}/{n} = {ok_scope / n:.0%}")
    print(f"both (Tier 2):   {ok_both}/{n} = {ok_both / n:.0%}")
    wrong = Counter(
        (r["expert_tier1"], r["agent_tier1"])
        for r in rows
        if r["agent_tier1"] != r["expert_tier1"]
    )
    print("Tier 1 mistakes (expert → agent):", dict(wrong.most_common(8)))
    print(f"details: {args.out}")


if __name__ == "__main__":
    main()
