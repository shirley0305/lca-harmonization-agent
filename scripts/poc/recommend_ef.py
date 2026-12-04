"""PoC 第一步：活动清单 → 每条活动的 EF 候选 Top-3（JSON）。

运行：
  uv run scripts/poc/recommend_ef.py --dry-run     # 只打印第一条要发给 LLM 的 prompt（不调用 LLM）
  uv run scripts/poc/recommend_ef.py --limit 2     # 先跑 2 条试试
  uv run scripts/poc/recommend_ef.py               # 跑全部，结果写到 outputs/ef_candidates.json

整体流程（后面 LangGraph 版会把每一步变成一个 node）：
  读活动清单 → 读候选因子库 → 每条活动：拼 prompt → 调 LLM → 用 Pydantic 校验 → 汇总输出

设计原则（答辩会问）：
  LLM 负责"理解和判断"（这条活动该配哪个因子、为什么）；
  代码负责"必须正确的事"（格式校验、因子 ID 是否真实存在、单位换算）。
"""

import argparse
import csv
import json
import os
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI
from pydantic import BaseModel, Field, ValidationError

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
ACTIVITIES_CSV = HERE / "synthetic_activities.csv"
CANDIDATES_CSV = HERE / "candidate_factors.csv"
OUTPUT_JSON = ROOT / "outputs" / "ef_candidates.json"


# ---------- 1. 定义"我们希望 LLM 返回什么形状"：Pydantic 模型 ----------
# 类比 Java：这就是 DTO 类 + @NotNull/@Min 这类校验注解。
# LLM 返回的 JSON 不一定靠谱，用它一检查，格式不对立刻报错，而不是悄悄带着错数据往下走。

class Candidate(BaseModel):
    rank: int = Field(ge=1, le=3)
    factor_id: str
    reason: str
    confidence: float = Field(ge=0, le=1)  # 0~1，之后审核页按它标黄（低置信度）
    unit_conversion_needed: bool


class Recommendation(BaseModel):
    candidates: list[Candidate] = Field(min_length=1, max_length=3)


# ---------- 2. 读数据（PoC 先用标准库 csv，Week 8 以后换 pandas） ----------

def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


# ---------- 3. 拼 prompt ----------
# system = 给模型定角色和规则；user = 这一次的具体问题。

SYSTEM_PROMPT = """You are an LCA (life cycle assessment) expert helping a researcher \
choose emission factors (EF) for activity data.
Rules:
- Only choose factors from the CANDIDATES list. Never invent a factor_id.
- Return up to 3 candidates, rank 1 = best.
- Prefer the factor whose technology, geography and unit best match the activity.
- Set unit_conversion_needed=true if the activity unit differs from the factor unit.
- confidence is 0-1: high only when the match is clear and units agree.
- Reply with JSON only, in this shape:
{"candidates":[{"rank":1,"factor_id":"F01","reason":"...","confidence":0.9,"unit_conversion_needed":false}]}"""


def build_user_prompt(activity: dict, candidates: list[dict]) -> str:
    cand_lines = "\n".join(
        f'{c["factor_id"]} | {c["name"]} | unit={c["unit"]} | geo={c["geography"]}'
        for c in candidates
    )
    return (
        f"ACTIVITY\n"
        f'  stage: {activity["stage"]}\n'
        f'  process: {activity["process"]}\n'
        f'  name: {activity["activity"]}\n'
        f'  amount: {activity["amount"]} {activity["unit"]}\n'
        f"  location: Singapore\n\n"
        f"CANDIDATES (factor_id | name | unit | geography)\n{cand_lines}"
    )


# ---------- 4. 调 LLM + 校验 ----------

def recommend(client: OpenAI, model: str, activity: dict, candidates: list[dict]) -> Recommendation:
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_user_prompt(activity, candidates)},
        ],
        response_format={"type": "json_object"},  # JSON mode：强制模型只输出 JSON
        temperature=0,  # 0 = 尽量每次给同样答案，便于对比和评估
    )
    raw = resp.choices[0].message.content
    rec = Recommendation.model_validate_json(raw)  # 形状不对 → ValidationError

    # Pydantic 只能查"形状"，查不了"内容是否真实"。
    # 防幻觉：模型可能编出一个不存在的 factor_id，这一步必须用代码拦住。
    valid_ids = {c["factor_id"] for c in candidates}
    for cand in rec.candidates:
        if cand.factor_id not in valid_ids:
            raise ValueError(f"LLM 编造了不存在的因子：{cand.factor_id}")
    return rec


# ---------- 5. 主流程 ----------

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None, help="只跑前 N 条")
    parser.add_argument("--dry-run", action="store_true", help="只打印第一条 prompt，不调 API")
    args = parser.parse_args()

    activities = read_csv(ACTIVITIES_CSV)[: args.limit]
    candidates = read_csv(CANDIDATES_CSV)
    factor_by_id = {c["factor_id"]: c for c in candidates}

    if args.dry_run:
        print("=== SYSTEM ===\n" + SYSTEM_PROMPT)
        print("\n=== USER ===\n" + build_user_prompt(activities[0], candidates))
        return

    load_dotenv(ROOT / ".env")
    client = OpenAI(base_url=os.environ["LLM_BASE_URL"], api_key=os.environ["LLM_API_KEY"])
    model = os.environ["LLM_MODEL"]

    results = []
    for i, act in enumerate(activities, start=1):
        print(f"\n[{i}/{len(activities)}] {act['activity']} ({act['amount']} {act['unit']})")
        try:
            rec = recommend(client, model, act, candidates)
        except (ValidationError, ValueError, json.JSONDecodeError) as e:
            # 一条失败不影响其他条；记录下来，之后统计失败率
            print(f"  ✗ 失败：{e}")
            results.append({"activity": act, "error": str(e)})
            continue

        for c in rec.candidates:
            f = factor_by_id[c.factor_id]
            flag = " ⚠单位需换算" if c.unit_conversion_needed else ""
            print(f"  #{c.rank} {f['name']} [{f['unit']}] conf={c.confidence:.2f}{flag}")
            print(f"      理由：{c.reason}")
        results.append({"activity": act, "recommendation": rec.model_dump()})

    OUTPUT_JSON.parent.mkdir(exist_ok=True)
    OUTPUT_JSON.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    ok = sum("recommendation" in r for r in results)
    print(f"\n完成：{ok}/{len(results)} 条成功，结果已写入 {OUTPUT_JSON.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
