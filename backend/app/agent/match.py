"""因子匹配的两次 LLM 判断：查询扩展（帮检索找候选）和排序（从候选里挑 Top-3）。

和 classify.py 一样分工：LLM 只做判断；拼 prompt、检查回答（防编造）都是这里的代码。

- 查询扩展：把日常说法“翻译”成因子库的说法（Uniform → polyester textile），一次问 EXPAND_BATCH 条
- 排序：一次问一条活动；候选编成 C01、C02…，LLM 只能回这些编号，回了不存在的编号一律丢掉
  排序 prompt 沿用 PoC，加了“没有合适因子就返回空列表”（Issue #8 ③）；
  10/19 又加了“可以用相近的代用品 / 主要材料”（专家常这样选，例如拖把杆按不锈钢算）
- 查询扩展 10/19 改版：除了活动本身，还要主要材料、代用产品、货运车型（漏检分析：漏掉的多数是这三类）
- 排序 10/21 改版（提高 Top-1）：候选行加上来源和 about（文献 / SEFR 因子代表什么产品——它们的名字常是论文标题，
  LLM 只看名字认不出 "Operating Margin Grid + …" 就是新加坡电网）；system prompt 写明新加坡 LCA 的通行做法：
  用电用新加坡电网因子、一般废弃物按新加坡焚烧、通用产品优先用通用数据集而不是某个品牌型号的研究、
  清洁化学品用 cleaning consumables、服务公司没写车型的货运按轻型商用车。
  第一版的废弃物规则说得太宽（报废车辆、电池、写明“回收”的也被改成焚烧，见 08 10/21）→ 加了例外；包车按 coach
  依据：10/19 全量评估里进了 Top-3 却没排第 1 的 78 条，约 6 成属于这几类
"""

import json
import re
from dataclasses import dataclass, field

from app.agent.retrieve import ECOINVENT, Candidate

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
- Prefer Singapore-specific factors (SEFR or literature, geo=SG) when they describe the same thing; otherwise use the best ecoinvent match.
  Each candidate shows its source and, for local factors, "about" = what the factor represents (their names are often study titles).
- Singapore practice that LCA practitioners follow:
  * Electricity used in Singapore (any device or machine): the Singapore grid factor (SEFR or literature grid, geo=SG), \
not an ecoinvent electricity dataset.
  * Waste generated in Singapore, including end-of-life office equipment and e-waste: general waste in Singapore \
is incinerated, so use the Singapore incineration factor for other / municipal waste (a material-specific one \
such as paper only when the waste item itself is that material, like a notebook), not an ecoinvent dismantling \
or mechanical-treatment dataset. Exceptions: \
if the activity says the waste is recycled, use a recycling or waste-material dataset, never incineration; \
end-of-life vehicles, e-bikes and batteries use their dedicated ecoinvent treatment dataset when one is a candidate.
  * A generic product type (laptop, desktop, phone, two-way radio): prefer the generic market dataset or a generic proxy; \
use a study of one brand or model only when the activity names that product or nothing generic fits.
  * Cleaning chemicals (detergent, bleach, soap, wax, disinfectant): the "cleaning consumables" dataset.
  * Freight in tonne-km by a service company with no vehicle size given: light commercial vehicle.
  * A private chartered bus or van is a coach, not a public bus.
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


def rank_prompt(
    item: MatchItem,
    candidates: list[Candidate],
    examples: list[tuple[str, str, int]] | tuple = (),
) -> str:
    """examples：纠错记忆里的相似活动 (活动名, 单位, 研究员选的因子 id)，S2。

    例子用候选编号指向因子（因子已由 retrieve 加进候选）；没有例子时 prompt 和以前完全一样
    （system prompt 不变，评估脚本的缓存仍然有效）。
    """
    lines = "\n".join(_candidate_line(n, c) for n, c in enumerate(candidates, start=1))
    text = (
        f"ACTIVITY\n  name: {item.name}\n  unit: {item.unit}\n  direction: {item.flow_type or 'n/a'}\n"
        f"\nCANDIDATES (id | name | unit | geography | source | about)\n{lines}"
    )
    number = {c.id: n for n, c in enumerate(candidates, start=1)}
    shown = [
        f'  - "{name}" ({unit or "no unit"}) -> C{number[factor_id]:02d}'
        for name, unit, factor_id in examples
        if factor_id in number
    ]
    if shown:
        text += (
            "\n\nPAST CORRECTIONS (the researcher chose these factors for similar activities; "
            "follow them when this activity is the same kind of thing, otherwise ignore them)\n"
            + "\n".join(shown)
        )
    return text


def _candidate_line(n: int, c: Candidate) -> str:
    """一行候选。ecoinvent 的名字本身就说明了产品，不加 about；本地因子加上 reference_product。"""
    line = (
        f"C{n:02d} | {c.name} | unit={c.unit} | geo={c.geography} | source={c.source}"
    )
    if c.source != ECOINVENT and c.reference_product:
        line += f" | about: {c.reference_product}"
    return line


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


# ---- 复核（12/7，第二个 Agent；只在评估脚本里用 --review 打开，效果好再接进系统） ----

# 规则和排序用的同一份（新加坡做法等），复核的人和排序的人按同样的标准判断
_RULES = RANK_PROMPT.split("Rules:\n", 1)[1].split("- Reply with JSON only")[0]

REVIEW_PROMPT = (
    "You are a second LCA (life cycle assessment) expert reviewing another expert's "
    "emission factor (EF) choice for activity data of a Singapore service company.\n"
    "You see the activity, the CANDIDATES and the first expert's top 3 with reasons. "
    "Pick the single best candidate. Keep the first expert's rank 1 unless another candidate "
    "clearly fits the activity better under the rules below.\n"
    "Rules:\n" + _RULES + "- Reply with JSON only: "
    '{"best":"C01","agree":true,"confidence":0.9,"reason":"..."}'
)

# 第 1 名的置信度低于这个才复核（审核页同一个门槛：≥ 0.9 的第 1 名约 95% 是对的，复核它们只是多花钱）
REVIEW_BELOW = 0.9


def review_prompt(
    item: MatchItem, candidates: list[Candidate], ranking: Ranking
) -> str:
    """排序的题目 + 第一个专家的 Top-3（用候选编号指向，理由原样给出）。"""
    number = {c.id: n for n, c in enumerate(candidates, start=1)}
    picks = "\n".join(
        f"  {p.rank}. C{number[p.factor.id]:02d} (confidence {p.confidence:.2f}): {p.reason}"
        for p in ranking.picks
    )
    return rank_prompt(item, candidates) + f"\n\nFIRST EXPERT'S TOP 3\n{picks}"


def parse_review(answer: dict, candidates: list[Candidate]) -> Pick | None:
    """复核的回答 → 它选的第 1 名；编号不在候选里（编造）或置信度不合格 → None（保持原样）。"""
    if not isinstance(answer, dict):
        return None
    m = CANDIDATE_ID.fullmatch(str(answer.get("best", "")))
    confidence = answer.get("confidence")
    if not m or not 1 <= int(m.group(1)) <= len(candidates):
        return None
    if not isinstance(confidence, int | float) or not 0 <= confidence <= 1:
        return None
    reason = "Reviewer: " + str(answer.get("reason") or "")
    return Pick(candidates[int(m.group(1)) - 1], 1, float(confidence), reason)


def apply_review(ranking: Ranking, best: Pick) -> Ranking:
    """复核同意 → 原样；不同意 → 它选的放第 1，原来的顺延（最多 3 个）。"""
    if best.factor.id == ranking.picks[0].factor.id:
        return ranking
    rest = [p for p in ranking.picks if p.factor.id != best.factor.id][: TOP_N - 1]
    return Ranking(
        picks=[best]
        + [Pick(p.factor, n, p.confidence, p.reason) for n, p in enumerate(rest, 2)]
    )
