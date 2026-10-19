"""因子匹配的两次 LLM 判断：查询扩展（帮检索找候选）和排序（从候选里挑 Top-3）。

和 classify.py 一样分工：LLM 只做判断；拼 prompt、检查回答（防编造）都是这里的代码。

- 查询扩展：把日常说法“翻译”成因子库的说法（Uniform → polyester textile），一次问 EXPAND_BATCH 条
- 排序：一次问一条活动；候选编成 C01、C02…，LLM 只能回这些编号，回了不存在的编号一律丢掉
  排序 prompt 沿用 PoC，加了“没有合适因子就返回空列表”（Issue #8 ③）；
  10/19 又加了“可以用相近的代用品 / 主要材料”（专家常这样选，例如拖把杆按不锈钢算）
- 查询扩展 10/19 改版：除了活动本身，还要主要材料、代用产品、货运车型（漏检分析：漏掉的多数是这三类）
"""

import json
import re
from dataclasses import dataclass, field

from app.agent.retrieve import Candidate

EXPAND_BATCH = 20
MAX_QUERIES = 6
TOP_N = 3

EXPAND_PROMPT = """You help search an emission-factor database (ecoinvent, Singapore SEFR, LCA literature).
For each activity below from a Singapore services company (cleaning, security or professional services),
give up to 6 short search phrases in database naming style. English only. Cover:
- the product, service, fuel, energy carrier, transport mode or waste treatment itself;
- for a physical item measured by mass (kg), the main material it is made of, named as the raw material
  (for example "polypropylene, granulate", "steel, chromium steel 18/8", "textile, nonwoven polyester");
- for a machine or device that may have no dataset of its own, a common similar product LCA practitioners
  use as a proxy (for example "vacuum cleaner" for a floor-care machine, "consumer electronics, mobile device"
  for a handheld gadget);
- for freight in tonne-km, the road vehicle class (for example "transport, freight, light commercial vehicle");
  for trips in person-km, the passenger mode.
Do not pad phrases with generic words such as production, per kg or waste treatment unless the activity is about waste.
Reply with JSON only: {"results": [{"id": <id>, "queries": ["...", "..."]}]}. Include every id."""

RANK_PROMPT = """You are an LCA (life cycle assessment) expert helping a researcher \
choose emission factors (EF) for activity data of a Singapore service company.
Rules:
- Only choose from the CANDIDATES list. Never invent an id.
- Return up to 3 candidates, rank 1 = best.
- Prefer Singapore-specific factors (SEFR or literature, geo=SG) when they fit; otherwise use the best ecoinvent match.
- Consider technology, geography and unit. Set unit_conversion_needed=true if units differ.
- confidence is 0-1.
- When no candidate is the item itself, a close proxy is acceptable, as LCA practitioners do: a similar product, \
or for an item measured by mass the material it is mainly made of. Say in the reason that it is a proxy.
- If no candidate describes this activity even as a proxy, return an empty list with no_suitable_factor=true and say why.
- Reply with JSON only: {"candidates":[{"rank":1,"id":"C01","reason":"...","confidence":0.9,"unit_conversion_needed":false}],"no_suitable_factor":false,"reason":""}"""


# ---- 查询扩展 ----


@dataclass(frozen=True)
class MatchItem:
    """要匹配的一条（同名、同单位、同输入输出的活动合并成一条）。"""

    id: int
    name: str  # 已脱敏
    unit: str | None
    flow_type: str | None


def expand_prompt(items: list[MatchItem]) -> str:
    rows = [{"id": i.id, "activity": i.name, "unit": i.unit} for i in items]
    return json.dumps({"activities": rows}, ensure_ascii=False)


def parse_expansions(answer: dict, items: list[MatchItem]) -> dict[int, list[str]]:
    """只收问过的 id、字符串关键词，每条最多 MAX_QUERIES 个；没回的 id 不在结果里（只是少了扩展，检索照做）。"""
    asked = {i.id for i in items}
    out: dict[int, list[str]] = {}
    rows = answer.get("results") if isinstance(answer, dict) else None
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or row.get("id") not in asked:
            continue
        queries = row.get("queries")
        if isinstance(queries, list):
            out[row["id"]] = [
                q.strip() for q in queries if isinstance(q, str) and q.strip()
            ][:MAX_QUERIES]
    return out


# ---- 排序 ----


def rank_prompt(item: MatchItem, candidates: list[Candidate]) -> str:
    lines = "\n".join(
        f"C{n:02d} | {c.name} | unit={c.unit} | geo={c.geography}"
        for n, c in enumerate(candidates, start=1)
    )
    return (
        f"ACTIVITY\n  name: {item.name}\n  unit: {item.unit}\n  direction: {item.flow_type or 'n/a'}\n"
        f"\nCANDIDATES (id | name | unit | geography)\n{lines}"
    )


@dataclass(frozen=True)
class Pick:
    factor: Candidate
    rank: int  # 1–3，按 LLM 给的顺序重新编号
    confidence: float
    reason: str


@dataclass(frozen=True)
class Ranking:
    picks: list[Pick] = field(default_factory=list)
    no_suitable_factor: bool = False
    reason: str = ""  # 没有合适因子时 LLM 给的理由


CANDIDATE_ID = re.compile(r"C(\d+)")


def parse_ranking(answer: dict, candidates: list[Candidate]) -> Ranking | None:
    """检查排序回答。返回 None = 回答不能用（要重试）。

    防编造：编号必须是 C01…C{len}；同一个候选只算一次；置信度要是 0–1 的数；最多 3 个。
    明确说“没有合适因子”且没给候选 → Ranking(no_suitable_factor=True)。
    """
    if not isinstance(answer, dict):
        return None
    rows = answer.get("candidates")
    rows = rows if isinstance(rows, list) else []
    valid = []
    for row in sorted(
        (r for r in rows if isinstance(r, dict)),
        key=lambda r: r.get("rank") if isinstance(r.get("rank"), int) else 99,
    ):
        m = CANDIDATE_ID.fullmatch(str(row.get("id", "")))
        confidence = row.get("confidence")
        if not m or not 1 <= int(m.group(1)) <= len(candidates):
            continue  # 编造的或超出范围的编号
        if not isinstance(confidence, int | float) or not 0 <= confidence <= 1:
            continue
        factor = candidates[int(m.group(1)) - 1]
        if any(v[0].id == factor.id for v in valid):
            continue
        valid.append((factor, float(confidence), str(row.get("reason") or "")))
    if valid:
        picks = [Pick(f, n, c, r) for n, (f, c, r) in enumerate(valid[:TOP_N], start=1)]
        return Ranking(picks=picks)
    if answer.get("no_suitable_factor") is True:
        return Ranking(no_suitable_factor=True, reason=str(answer.get("reason") or ""))
    return None
