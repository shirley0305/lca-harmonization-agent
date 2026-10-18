"""活动分类：Tier 1 类别 + 范围（照专家 Matrix 的 Hotspot categories sheet）。

LLM 只负责“判断”：从固定清单里选；这里的代码负责“规则”：拼 prompt、检查回答合不合法、拼出类别名。
类别名 = Tier 1 + 范围，如 “Electricity (Office)”、“Transport (Employee Commute)”。
专家写的 “(Cleaning related)” / “(Security related)” 在系统里统一叫 “(Service related)”，
这样换一个行业也能用。
"""

import json
from dataclasses import dataclass

TIER1 = ("Materials and equipment", "Electricity", "Waste", "Transport")
SCOPE_LABELS = {
    "office": "Office",
    "service": "Service related",
    "commute": "Employee Commute",
}
# 合法的类别名（审核页下拉框用）：每个 Tier 1 配 Office / Service related，Transport 另有 Employee Commute
CATEGORIES = tuple(
    f"{tier1} ({label})"
    for tier1 in TIER1
    for scope, label in SCOPE_LABELS.items()
    if scope != "commute" or tier1 == "Transport"
)
# 合法的类别名（审核时下拉框用）：每个 Tier 1 配 Office / Service related，Transport 另有 Employee Commute
CATEGORIES = tuple(
    f"{tier1} ({label})"
    for tier1 in TIER1
    for scope, label in SCOPE_LABELS.items()
    if scope != "commute" or tier1 == "Transport"
)
FLOW_TYPES = ("input", "output")
BATCH_SIZE = 30  # 一次请求分类几条：太多回答容易漏，太少请求次数多

SYSTEM_PROMPT = f"""You classify activity data of a life cycle assessment (LCA) for a service company
(for example cleaning, security or professional services) in Singapore.

For each activity choose:
1. "tier1", exactly one of: {", ".join(TIER1)}
   - Materials and equipment: goods, consumables and equipment bought or used (devices, uniforms,
     chemicals, paper, water use).
   - Electricity: electricity used to run equipment or premises (e.g. "Electricity (laptop)").
   - Waste: waste, wastewater and end-of-life treatment of anything (e.g. "Waste (laptop)").
   - Transport: moving people or goods, including vehicle fuel (diesel, petrol), employee commuting
     and transporting waste to treatment facilities.
2. "scope", exactly one of: office, service, commute
   - office: office and administration (computers, printers, paper, office electricity and waste).
   - service: delivering the service on site (operations equipment, consumables, vehicles).
   - commute: employees travelling between home and work. Only with tier1 Transport.
3. "flow_type" (only when the activity has "flow_type": null): "input" for something consumed or
   used, "output" for waste or emissions released.

Use the stage and unit as hints. Answer with JSON only:
{{"results": [{{"id": <id>, "tier1": "...", "scope": "...", "flow_type": "..."}}]}}
Include every id exactly once. Leave out "flow_type" when the activity already has one."""


@dataclass(frozen=True)
class Item:
    """要分类的一条（同名、同单位、同阶段的活动合并成一条，只问一次）。"""

    id: int
    name: str  # 已脱敏
    unit: str | None
    stage: str | None
    flow_type: str | None  # 文件里已有就不用 LLM 判断


@dataclass(frozen=True)
class Classification:
    tier1: str
    scope: str
    flow_type: str | None  # 只在 Item.flow_type 为空时由 LLM 给出

    @property
    def category(self) -> str:
        return f"{self.tier1} ({SCOPE_LABELS[self.scope]})"


def user_prompt(items: list[Item]) -> str:
    rows = [
        {
            "id": i.id,
            "activity": i.name,
            "unit": i.unit,
            "stage": i.stage,
            "flow_type": i.flow_type,
        }
        for i in items
    ]
    return json.dumps({"activities": rows}, ensure_ascii=False)


def parse(answer: dict, items: list[Item]) -> dict[int, Classification]:
    """只收合法的回答：id 是问过的、值在清单里、commute 只配 Transport、该给 flow_type 时给了。

    不合法或漏掉的 id 不在返回值里，由调用方决定重试还是交给人。
    """
    by_id = {i.id: i for i in items}
    results: dict[int, Classification] = {}
    rows = answer.get("results") if isinstance(answer, dict) else None
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        item = by_id.get(row.get("id"))
        tier1, scope = row.get("tier1"), row.get("scope")
        if (
            item is None
            or item.id in results
            or tier1 not in TIER1
            or scope not in SCOPE_LABELS
        ):
            continue
        if scope == "commute" and tier1 != "Transport":
            continue
        flow_type = None
        if item.flow_type is None:
            flow_type = row.get("flow_type")
            if flow_type not in FLOW_TYPES:
                continue
        results[item.id] = Classification(tier1, scope, flow_type)
    return results
