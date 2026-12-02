"""研究问答（C1，FR-22）：研究员在任何一步用一句话提问，Agent 自己决定查什么，回答并注明依据。

11/2 用户意见：问答不只关于结果——数据（Inventory）、审核（Review）、结果都可以问，入口放在侧栏、每一页都能打开。
还没算出结果时（Goal & Scope 没填完、因子还没审核），用到结果的工具如实告诉 LLM “还没有结果”及原因。

为什么是 agent 而不是固定流程：分类、匹配每次都走同样几步（workflow，见 graph.py / match_graph.py）；
问答要看问题决定查什么——“为什么通勤是热点”要先看热点、再看那几条活动；“还有哪些没审核”要看审核进度。
所以这里是 planner + tools（学长项目里多智能体的简化版）：

    问题 → LLM（planner）选一个工具和参数 → 代码执行工具 → 结果交回 LLM → … → LLM 写回答

- **工具全是确定性代码**（app/lcia.py、interpretation.py、sensitivity.py、derivation.py、data_checks.py、
  审核状态），数字只来自工具；LLM 不算数，只决定查什么、把读数组织成回答
- 每一步只用 complete_json（和匹配同一个客户端，测试换 FakeLLM）：LLM 回 {"tool", "args"} 或 {"answer", "activity_ids"}
- 最多 MAX_STEPS 次工具调用；到了还没回答 → 再问一次、要求只用已有结果回答
- 回答引用的活动必须在工具结果里出现过（防编造）；没出现过的去掉
- 发给 LLM 的活动名用脱敏后的 name_scrubbed（和匹配一样，NFR-07 数据最小化）
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.llm import LLMClient, LLMFormatError
from app.data_checks import CHECKS, find_issues
from app.dqr import DIMENSIONS
from app.ghg_scope import ghg_scope, label
from app.interpretation import interpret
from app.lcia import FlowImpact, GoalScopeIncomplete, LciaResult, calculate
from app.models import Activity, Datapoint, EfMapping, EmissionFactor, MappingStatus
from app.sensitivity import flow_sensitivity, most_sensitive
from app.uncertainty import analyse

MAX_STEPS = 5
GAVE_UP = "Sorry, I could not put an answer together this time. Try asking again, perhaps in other words."
MAX_QUESTION = 500
LOW_CONFIDENCE = 0.9  # 和审核页一样（app/api/mappings.py）

# 研究员在哪一页提问（页面传来，帮 LLM 猜问题的背景）
PAGES = {
    "overview": "the study overview",
    "goal_scope": "the Goal & Scope page",
    "inventory": "the Inventory page (imported activity data)",
    "review": "the Review page (checking the suggested emission factors)",
    "results": "the Results page",
}


def _r(v: float | None) -> float | None:
    """给 LLM 看的数字：4 位有效数字（够说清楚，又省 token）。"""
    return None if v is None else float(f"{v:.4g}")


def _pct(v: float | None, sign: bool = False) -> str | None:
    """占比、变化写成带 % 的文字（11/3 实测：只给 0.082，DeepSeek 当成了 0.082 kg）。"""
    if v is None:
        return None
    return f"{v * 100:+.1f}%" if sign else f"{v * 100:.1f}%"


def load_results(session: Session, dp: Datapoint) -> tuple[LciaResult | None, str]:
    """算出结果交给工具用；还算不出时返回 None 和原因（问答接口和 MCP server 共用）。"""
    try:
        result = calculate(session, dp)
    except GoalScopeIncomplete:
        return None, (
            "the functional unit, reference amount or impact categories are not set (Goal & Scope page)"
        )
    if not any(c.coverage.with_value for c in result.categories):
        return None, "no emission factor has been approved yet (Review page)"
    return result, ""


class ToolError(Exception):
    """工具用不了（参数不对、还没有结果）：把说明交回给 LLM，让它换个查法或如实回答。"""


@dataclass
class Context:
    """一次提问用到的东西：结果只算一次，所有工具共用。"""

    session: Session
    dp: Datapoint
    result: LciaResult | None  # 还没算出结果时为 None
    no_results: str = ""  # result 为 None 的原因
    seen: dict[int, str] = field(
        default_factory=dict
    )  # 工具结果里出现过的活动 id → 脱敏名

    @property
    def default_code(self) -> str | None:
        if self.result is None or not self.result.categories:
            return None
        codes = [c.category.code for c in self.result.categories]
        return "gwp100" if "gwp100" in codes else codes[0]

    def unit(self, code: str) -> str:
        """指标的单位，加在每功能单位后面，如 “kg CO2-eq per functional unit”（11/3：没给单位时模型写出光秃秃的数）。"""
        c = next(c for c in self.results().categories if c.category.code == code)
        return f"{c.category.unit} per functional unit"

    def results(self) -> LciaResult:
        if self.result is None:
            raise ToolError(f"No results yet: {self.no_results}")
        return self.result

    def code(self, args: dict) -> str:
        codes = [c.category.code for c in self.results().categories]
        code = str(args.get("category") or self.default_code)
        if code not in codes:
            raise ToolError(
                f"Unknown impact category '{code}'. Use one of: {', '.join(codes)}."
            )
        return code

    def activity(self, activity_id: Any) -> Activity:
        try:
            aid = int(activity_id)
        except (TypeError, ValueError) as e:
            raise ToolError(
                "activity_id must be a number from an earlier tool result."
            ) from e
        a = self.session.get(Activity, aid)
        if a is None or a.datapoint_id != self.dp.id:
            raise ToolError(f"No activity {aid} in this study.")
        return a

    def flow(self, activity_id: Any) -> FlowImpact:
        aid = self.activity(activity_id).id
        f = next((f for f in self.results().flows if f.activity.id == aid), None)
        if f is None:
            raise ToolError(f"Activity {aid} is not in the results.")
        return f

    def cite(self, item: "FlowImpact | Activity") -> dict[str, Any]:
        a = item.activity if isinstance(item, FlowImpact) else item
        self.seen[a.id] = a.name_scrubbed
        return {"id": a.id, "name": a.name_scrubbed, "stage": a.stage}

    def activities(self) -> list[Activity]:
        return list(
            self.session.scalars(
                select(Activity)
                .where(Activity.datapoint_id == self.dp.id)
                .order_by(Activity.id)
            )
        )


# ---------- 工具：研究和数据（任何时候都能用） ----------


def overview(ctx: Context, args: dict) -> dict:
    dp = ctx.dp
    acts = ctx.activities()
    out: dict[str, Any] = {
        "study": dp.name,
        "functional_unit": dp.functional_unit,
        "reference_flow": f"{_r(dp.reference_amount)} {dp.reference_unit or ''}".strip()
        or None,
        "stages": [s.name for s in dp.stages],
        "impact_categories": [
            f"{c.code} ({c.method} {c.name}, {c.unit})" for c in dp.impact_categories
        ],
        "activities": len(acts),
        "activities_classified": sum(1 for a in acts if a.category),
    }
    if ctx.result is None:
        out["results"] = f"not available yet: {ctx.no_results}"
    else:
        out["results_per_functional_unit"] = [
            {
                "category": c.category.code,
                "unit": c.category.unit,
                "per_functional_unit": _r(c.per_fu),
                "activities_counted": f"{c.coverage.with_value} of {c.coverage.flows}",
            }
            for c in ctx.result.categories
        ]
        out["warnings"] = ctx.result.warnings[:5]
    return out


def find_activities(ctx: Context, args: dict) -> dict:
    """按名字、阶段或类别找活动（如 “commute”、“electricity”）。"""
    text = str(args.get("text") or "").strip().lower()
    if not text:
        raise ToolError("Give some text to search for, e.g. 'commute'.")
    hits = [
        a
        for a in ctx.activities()
        if text in a.name_scrubbed.lower()
        or text in (a.stage or "").lower()
        or text in (a.category or "").lower()
    ]
    flows = {f.activity.id: f for f in ctx.result.flows} if ctx.result else {}
    code = ctx.default_code
    total = (
        next((c.per_fu for c in ctx.result.categories if c.category.code == code), 0)
        if ctx.result
        else 0
    )
    rows = []
    for a in hits:
        f = flows.get(a.id)
        value = f.impacts.get(code) if f and code else None  # impacts 已经是每功能单位
        row: dict[str, Any] = {
            **ctx.cite(a),
            "category_tier2": a.category,
            "quantity": _r(a.std_quantity if a.std_unit else a.quantity),
            "unit": a.std_unit or a.unit,
        }
        if code:
            row["value"] = _r(value)
            row["share"] = _pct(value / total) if value is not None and total else None
        rows.append(row)
    rows.sort(key=lambda r: -abs(r.get("value") or 0))
    return {
        "matches": len(rows),
        "impact_category": code,
        "unit": ctx.unit(code) if code else None,
        "activities": rows[:15],
    }


def review_status(ctx: Context, args: dict) -> dict:
    """因子审核到哪了：已接受、待审（其中置信度低的）、没有合适因子、没匹配。"""
    acts = {a.id: a for a in ctx.activities()}
    mappings = ctx.session.scalars(
        select(EfMapping).where(EfMapping.activity_id.in_(acts))
    )
    by_activity = {m.activity_id: m for m in mappings}
    groups: dict[str, list[Activity]] = {
        "approved": [],
        "waiting_for_review": [],
        "low_confidence_among_waiting": [],
        "no_suitable_factor": [],
        "not_matched_yet": [],
    }
    for a in acts.values():
        m = by_activity.get(a.id)
        if m is None or (
            not m.suggestions
            and m.chosen_factor_id is None
            and not m.no_suitable_factor
        ):
            groups["not_matched_yet"].append(a)
        elif m.no_suitable_factor:
            groups["no_suitable_factor"].append(a)
        elif m.status == MappingStatus.APPROVED:
            groups["approved"].append(a)
        else:
            groups["waiting_for_review"].append(a)
            latest = max((s.agent_run_id for s in m.suggestions), default=None)
            top = next(
                (s for s in m.suggestions if s.agent_run_id == latest and s.rank == 1),
                None,
            )
            if top is not None and top.confidence < LOW_CONFIDENCE:
                groups["low_confidence_among_waiting"].append(a)
    return {
        "activities": len(acts),
        **{k: len(v) for k, v in groups.items()},
        "examples": {
            k: [ctx.cite(a) for a in v[:5]]
            for k, v in groups.items()
            if v and k != "approved"
        },
    }


def data_issues(ctx: Context, args: dict) -> dict:
    """自动发现的数据问题（FR-16）里还没处理的。"""
    acts = {a.id: a for a in ctx.activities()}
    open_ = [i for i in find_issues(ctx.session, ctx.dp.id) if not i.dismissed]
    by_type: dict[str, int] = {}
    for i in open_:
        by_type[CHECKS[i.type]] = by_type.get(CHECKS[i.type], 0) + 1
    return {
        "open_issues": len(open_),
        "by_type": by_type,
        "issues": [
            {
                **ctx.cite(acts[i.activity_id]),
                "problem": CHECKS[i.type],
                "reason": i.message,
            }
            for i in open_[:12]
        ],
    }


def activity_details(ctx: Context, args: dict) -> dict:
    """一条活动：数量、阶段、类别、因子（选中的或 Agent 的建议）、结果、数据问题、推算过程。"""
    from app.api.derivation import derivation_out  # 推算过程（第 6 项）

    a = ctx.activity(args.get("activity_id"))
    out: dict[str, Any] = {
        **ctx.cite(a),
        "process": a.process,
        "type": a.flow_type,
        "category_tier2": a.category,
        "quantity_in_file": f"{_r(a.quantity)} {a.unit or ''}".strip(),
        "standard_quantity": f"{_r(a.std_quantity)} {a.std_unit}"
        if a.std_unit
        else None,
    }
    m = ctx.session.scalars(
        select(EfMapping).where(EfMapping.activity_id == a.id)
    ).first()
    if m is not None:
        latest = max((s.agent_run_id for s in m.suggestions), default=None)
        chosen = (
            ctx.session.get(EmissionFactor, m.chosen_factor_id)
            if m.chosen_factor_id
            else None
        )

        def factor(s):
            return ctx.session.get(EmissionFactor, s.factor_id)

        out["factor_review"] = {
            "status": "no suitable factor" if m.no_suitable_factor else str(m.status),
            "chosen_factor": chosen.name if chosen else None,
            "agent_suggestions": [
                {
                    "rank": s.rank,
                    "factor": factor(s).name,
                    "unit": factor(s).unit,
                    "confidence": _r(s.confidence),
                    "reason": s.reason[:200],
                }
                for s in sorted(m.suggestions, key=lambda s: s.rank)
                if s.agent_run_id == latest
            ],
        }
    if ctx.result is not None:
        f = next((f for f in ctx.result.flows if f.activity.id == a.id), None)
        if f is not None:
            out["result"] = {
                "factor": None
                if f.factor is None
                else {
                    "name": f.factor.name,
                    "unit": f.factor.unit,
                    "source": f.factor.source.name if f.factor.source else None,
                    "geography": f.factor.geography,
                },
                "unit_conversion": _r(f.conversion_factor),
                "per_functional_unit": {code: _r(v) for code, v in f.impacts.items()},
                "not_counted_because": f.missing or None,
            }
    issues = [
        i
        for i in find_issues(ctx.session, ctx.dp.id)
        if i.activity_id == a.id and not i.dismissed
    ]
    if issues:
        out["open_data_issues"] = [f"{CHECKS[i.type]}: {i.message}" for i in issues]
    d = derivation_out(ctx.session, a)
    if d.available:
        out["how_the_quantity_was_worked_out"] = {
            "formula": d.expression,
            "assumptions": [
                {
                    "parameter": s.label,
                    "value": _r(s.value),
                    "unit": s.unit,
                    "note": s.note[:120],
                }
                for s in d.steps
                if s.kind == "assumption"
            ],
            "company_data": [
                {"parameter": s.label, "value": _r(s.value), "unit": s.unit}
                for s in d.steps
                if s.kind == "company"
            ],
        }
    return out


def assumptions(ctx: Context, args: dict) -> dict:
    """计算表里标为“假设”的参数（第 6 项的推算过程），按所在活动占结果的比例从大到小。"""
    from app.api.derivation import derivation_out

    code = ctx.default_code
    flows = {f.activity.id: f for f in ctx.result.flows} if ctx.result else {}
    total = (
        next((c.per_fu for c in ctx.result.categories if c.category.code == code), 0)
        if ctx.result
        else 0
    )
    rows = []
    for a in ctx.activities():
        d = derivation_out(ctx.session, a)
        if not d.available:
            continue
        f = flows.get(a.id)
        value = f.impacts.get(code) if f and code else None
        share = value / total if value is not None and total else None
        for s in d.steps:
            if s.kind != "assumption":
                continue
            rows.append(
                (
                    abs(share or 0),
                    {
                        "activity": ctx.cite(a),
                        "activity_share_of_result": _pct(share),
                        "parameter": s.label,
                        "value": _r(s.value),
                        "unit": s.unit,
                        "note": s.note[:120],
                        "changed_by_researcher": s.changed,
                    },
                )
            )
    rows.sort(key=lambda r: -r[0])
    if not rows:
        return {
            "assumptions": 0,
            "note": "No parameters are marked as assumptions in this study. Only activities imported from "
            "calculation sheets keep the parameters behind their quantities.",
        }
    return {
        "assumptions": len(rows),
        "impact_category": code,
        "largest": [r for _, r in rows[:15]],
    }


# ---------- 工具：结果（要先有结果） ----------


def hotspots(ctx: Context, args: dict) -> dict:
    code = ctx.code(args)
    it = interpret(ctx.results(), code, top=0)
    total = it.total or 0

    def cells(cs, limit):
        rows = sorted(cs, key=lambda c: abs(c.value), reverse=True)[:limit]
        return [
            {
                "stage": c.stage,
                "category": c.category,
                "value": _r(c.value),
                "share": _pct(c.value / total) if total else None,
            }
            for c in rows
        ]

    by_stage: dict[str, float] = {}
    for c in it.tier1_cells:
        by_stage[c.stage] = by_stage.get(c.stage, 0) + c.value
    return {
        "category": code,
        "unit": ctx.unit(code),
        "total_per_functional_unit": _r(total),
        "by_stage": [
            {"stage": s, "value": _r(v), "share": _pct(v / total) if total else None}
            for s, v in sorted(by_stage.items(), key=lambda x: -abs(x[1]))
        ],
        "tier1_hotspots": cells(it.tier1_cells, 8),
        "tier2_hotspots": cells(it.tier2_cells, 8),
    }


def top_activities(ctx: Context, args: dict) -> dict:
    code = ctx.code(args)
    n = max(1, min(int(args.get("n") or 10), 20))
    it = interpret(ctx.results(), code, top=n)
    return {
        "category": code,
        "unit": ctx.unit(code),
        "total_per_functional_unit": _r(it.total),
        "activities": [
            {
                **ctx.cite(c.flow),
                "category_tier2": c.flow.activity.category,
                "value": _r(c.value),
                "share": _pct(c.share),
                "factor": c.flow.factor.name if c.flow.factor else None,
            }
            for c in it.contributors
        ],
    }


def sensitivity(ctx: Context, args: dict) -> dict:
    code = ctx.code(args)
    result = ctx.results()
    if args.get("activity_id") is not None:
        fs = flow_sensitivity(ctx.session, result, ctx.flow(args["activity_id"]))
        rows = [fs] if fs else []
    else:
        rows = most_sensitive(
            ctx.session, result, code, top=max(1, min(int(args.get("n") or 5), 10))
        )
    current = next(c for c in result.categories if c.category.code == code)
    return {
        "category": code,
        "unit": current.category.unit,
        "current_total_per_functional_unit": _r(current.per_fu),
        "activities": [
            {
                **ctx.cite(fs.flow),
                "current_factor": fs.flow.factor.name if fs.flow.factor else None,
                "alternatives": [
                    {
                        "factor": o.factor.name,
                        "total_per_functional_unit_with_this_factor": _r(
                            o.results[code].total
                        ),
                        "change_in_total": _pct(o.results[code].change, sign=True),
                        "why_not_calculated": o.results[code].missing,
                    }
                    for o in fs.options
                    if not o.current
                ],
            }
            for fs in rows
        ],
    }


def completeness(ctx: Context, args: dict) -> dict:
    code = ctx.code(args)
    it = interpret(ctx.results(), code, top=0)
    return {
        "category": code,
        "not_counted": {
            reason: {
                "activities": len(items),
                "examples": [ctx.cite(f) for f, _ in items[:5]],
            }
            for reason, items in it.missing.items()
        },
    }


def uncertainty(ctx: Context, args: dict) -> dict:
    """95% 范围（FR-34）和撑宽范围最多的活动（11/3 补：问答以前不知道不确定性）。"""
    from app.api.data_quality import (
        activity_ratings,
    )  # 放在这里：避免和接口模块循环导入

    code = ctx.code(args)
    u = analyse(
        ctx.results(), code, activity_ratings(ctx.session, ctx.dp, ctx.activities())
    )
    flows = {f.activity.id: f for f in ctx.results().flows}

    def weakest(scores: dict) -> str | None:
        rated = {d: v for d, v in scores.items() if v is not None}
        if not rated:
            return None
        d = max(DIMENSIONS, key=lambda d: rated.get(d, 0))
        return f"{d} {rated[d]} (1 best, 5 worst)"

    return {
        "category": code,
        "unit": ctx.unit(code),
        "total_per_functional_unit": _r(u.total),
        "range_95_percent": [_r(u.low), _r(u.high)],
        "range_relative_to_total": (
            f"{_pct(u.low / u.total - 1, sign=True)} / {_pct(u.high / u.total - 1, sign=True)}"
            if u.total
            else None
        ),
        "simulated_runs": u.runs,
        "widest_spread_first": [
            {
                **ctx.cite(flows[f.activity_id]),
                "share_of_result": _pct(f.share),
                "share_of_the_spread": _pct(f.spread_share),
                "weakest_data_quality_score": weakest(f.scores),
            }
            for f in u.flows[:5]
        ],
        "method": "Each activity varies with its data quality scores (ecoinvent pedigree method); "
        "the factors' own uncertainty is not included.",
    }


def ghg_scopes(ctx: Context, args: dict) -> dict:
    """按 GHG scope（FR-35）的总量：Scope 1 / 2 / 3 和 Scope 3 的各类别；规则拿不准的活动条数。"""
    code = ctx.code(args)
    it = interpret(ctx.results(), code, top=0)
    total = it.total or 0
    rows: dict[str, float] = {}
    for c in it.ghg_cells:
        rows[c.category] = rows.get(c.category, 0) + c.value
    by_scope = {
        n: sum(v for k, v in rows.items() if k.startswith(f"Scope {n} "))
        for n in (1, 2, 3)
    }
    # 每个 scope、每一行贡献最大的活动（11/5：以前只引用待确认的活动，回答的 “Based on” 只列那几条）
    largest: dict[str, tuple[FlowImpact, float]] = {}
    for f in ctx.results().flows:
        value = f.impacts.get(code)
        if value is None:
            continue
        a = f.activity
        g = ghg_scope(a.raw_name, a.category, a.std_unit or a.unit, a.ghg_scope)
        if g is None:
            continue
        for key in (label(g.code), f"Scope {g.code.split('.')[0]}"):
            if key not in largest or abs(value) > abs(largest[key][1]):
                largest[key] = (f, value)

    def biggest(key: str) -> dict | None:
        if key not in largest:
            return None
        f, value = largest[key]
        return {**ctx.cite(f), "value": _r(value)}

    unsure = []
    for a in ctx.activities():
        g = ghg_scope(a.raw_name, a.category, a.std_unit or a.unit, a.ghg_scope)
        if g is not None and not g.sure:
            unsure.append(a)
    return {
        "category": code,
        "unit": ctx.unit(code),
        "total_per_functional_unit": _r(total),
        "by_scope": [
            {
                "scope": f"Scope {n}",
                "value": _r(v),
                "share": _pct(v / total) if total else None,
                "largest_activity": biggest(f"Scope {n}"),
            }
            for n, v in by_scope.items()
        ],
        "rows": [
            {
                "ghg_scope": k,
                "value": _r(v),
                "share": _pct(v / total) if total else None,
                "largest_activity": biggest(k),
            }
            for k, v in sorted(rows.items(), key=lambda x: -abs(x[1]))
        ],
        "activities_to_check": {
            "count": len(unsure),
            "why": "Transport where the data does not say whether the company owns the vehicle "
            "(own vehicle = Scope 1, otherwise Scope 3).",
            "examples": [ctx.cite(a) for a in unsure[:3]],
        },
        "scope_names": {"1": label("1"), "2": label("2")},
    }


@dataclass
class Tool:
    run: Callable[[Context, dict], dict]
    description: str
    args: str


TOOLS: dict[str, Tool] = {
    "overview": Tool(overview, "The study: functional unit, stages, impact categories, number of activities, and totals if results exist.", "{}"),
    "find_activities": Tool(find_activities, "Find activities whose name, stage or category contains a word (e.g. 'commute', 'electricity', 'waste').", '{"text": word}'),
    "activity_details": Tool(activity_details, "One activity: quantity, stage, category, the chosen factor or the agent's suggestions, its result, open data issues, and for calculation sheets the formula and assumptions behind the quantity.", '{"activity_id": id}'),
    "assumptions": Tool(assumptions, "Parameters marked as assumptions in calculation sheets (e.g. operating hours, load factors), largest share of the result first.", "{}"),
    "review_status": Tool(review_status, "How far the factor review is: approved, waiting (and low confidence), no suitable factor, not matched yet.", "{}"),
    "data_issues": Tool(data_issues, "Data problems found automatically in the imported data that are still open (wrong signs, units, duplicates…).", "{}"),
    "hotspots": Tool(hotspots, "Results: totals by life cycle stage and the largest stage × category cells.", '{"category"?: code}'),
    "top_activities": Tool(top_activities, "Results: the activities that contribute most, with their share and factor.", '{"category"?: code, "n"?: 1-20}'),
    "sensitivity": Tool(sensitivity, "Results: how the total changes if an activity's factor is replaced by the agent's other suggestions; without activity_id, the activities whose factor choice matters most.", '{"category"?: code, "activity_id"?: id, "n"?: 1-10}'),
    "uncertainty": Tool(uncertainty, "Results: the 95% range of the total from the data quality of each activity, and the activities that widen it most.", '{"category"?: code}'),
    "ghg_scopes": Tool(ghg_scopes, "Results: totals by GHG scope (Scope 1 direct, Scope 2 purchased electricity, Scope 3 value chain and its categories) with the largest activity in each, and activities whose scope needs checking.", '{"category"?: code}'),
    "completeness": Tool(completeness, "Results: activities not counted in the result and why.", '{"category"?: code}'),
}  # fmt: skip


SYSTEM = """You answer a researcher's questions about one life cycle assessment (LCA) study in CRADLE:
its activity data, the review of emission factors and the results. The researcher is on {page}.
You cannot see the data directly. Call tools to look things up, one tool per step, then answer.

Tools:
{tools}

Each reply is one JSON object, either
  {{"tool": "<name>", "args": {{...}}}}                      to look something up, or
  {{"answer": "<text>", "activity_ids": [<ids>]}}             when you can answer.

Rules:
- Every number in the answer must come from a tool result; never estimate or invent one. Give units.
- activity_ids: the activities your answer is based on (ids from tool results).
- Keep the answer short: at most four sentences (about 80 words), plain text, in the language of the question.
- Name activities by their name; never write ids, tool names, field names (like "not_matched_yet") or impact category codes (like "gwp100") in the answer; use the category names given below.
- Mention at most three activities by name; the list of activities you are based on is shown under the answer.
- "Assumptions" means parameters marked as assumptions (use the assumptions tool); do not substitute the factor sensitivity for them.
- Explain the reason when the tools show it (e.g. a large quantity, a high factor, an assumption).
- If the tools cannot answer the question (e.g. there are no results yet), say so and what to do next; never guess.
- {results}"""


@dataclass
class Step:
    tool: str
    args: dict
    error: str | None = None


@dataclass
class Answer:
    answer: str
    activities: list[tuple[int, str]]  # (id, 脱敏名字)
    steps: list[Step]
    tokens: int
    chart: dict | None = (
        None  # 回答下面的小条形图（chart_from，数字来自工具，不经过 LLM）
    )


# ---------- 回答下面的小条形图（11/3 用户要的可视化） ----------
#
# 从这次查过的工具结果里挑最后一个能画的，画成最多 5 条横条。数字直接取工具结果，LLM 不参与，所以和计算一致。
#   hotspots → 各阶段占比；top_activities / find_activities → 活动占比；assumptions → 假设所在活动的占比；
#   sensitivity → 换成每个备选因子后总量变多少（有正有负）；uncertainty → 各活动占范围宽度的比例；
#   ghg_scopes → 各 GHG scope 的占比。其他工具（审核进度、数据问题、详情）不画。

CHART_ROWS = 5


def _num(pct: str | None) -> float | None:
    """“93.1%” / “+8.2%” → 0.931 / 0.082（工具给 LLM 的是文字，图要数）。"""
    if not pct:
        return None
    try:
        return float(pct.rstrip("%")) / 100
    except ValueError:
        return None


def _share_rows(items, label, activity_id=lambda r: None) -> list[dict]:
    rows = []
    for r in items:
        v = _num(r.get("share") if "share" in r else r.get("activity_share_of_result"))
        if v is None:
            continue
        rows.append(
            {
                "label": label(r),
                "activity_id": activity_id(r),
                "value": v,
                "text": f"{v * 100:.1f}%",
            }
        )
    rows.sort(key=lambda r: -abs(r["value"]))
    return rows[:CHART_ROWS]


# 问题里的词 → 优先画哪个工具的图（11/3 用户要求：同类问题配同一种图，不随 Agent 查的路线变）
CHART_FOR_QUESTION = [
    (("hotspot", "stage", "where", "热点", "阶段"), "hotspots"),
    (("sensitiv", "swap", "alternative", "敏感", "换因子"), "sensitivity"),
    (("assumption", "假设"), "assumptions"),
    (
        ("uncertain", "range", "reliab", "trust", "confiden", "不确定", "范围", "可信"),
        "uncertainty",
    ),
    (
        (
            "ghg",
            "scope 1",
            "scope 2",
            "scope 3",
            "scope1",
            "scope2",
            "scope3",
            "direct emission",
        ),
        "ghg_scopes",
    ),
    (("contribut", "largest", "biggest", "top", "贡献", "最大"), "top_activities"),
]


def pick_chart(question: str, charts: dict[str, dict]) -> dict | None:
    """按问题类型选图；问题里没有这些词，或那个工具没查过，就用最后一个能画的。"""
    q = question.lower()
    for words, tool in CHART_FOR_QUESTION:
        if tool in charts and any(w in q for w in words):
            return charts[tool]
    return next(reversed(charts.values()), None)


def chart_from(tool: str, out: dict) -> dict | None:
    rows: list[dict] = []
    kind = "share"
    category = out.get("category") or out.get("impact_category")
    of = f" of {category}" if category else ""
    if tool == "hotspots":
        rows = _share_rows(out.get("by_stage", []), lambda r: r["stage"])
        title = f"Share{of} by life cycle stage"
        # 一个阶段占了九成以上（如专业服务全在 Organization Level）：按阶段画只有一根满格的条，
        # 改按 Tier 1 类别画（11/3 用户截图：Pro test 100% / 0%，回答讲的却是类别）
        if not rows or rows[0]["value"] >= 0.9:
            by_cat: dict[str, float] = {}
            for c in out.get("tier1_hotspots", []):
                v = _num(c.get("share"))
                if v is not None:
                    by_cat[c["category"]] = by_cat.get(c["category"], 0) + v
            if len(by_cat) > 1:
                rows = sorted(
                    (
                        {
                            "label": k,
                            "activity_id": None,
                            "value": v,
                            "text": f"{v * 100:.1f}%",
                        }
                        for k, v in by_cat.items()
                    ),
                    key=lambda r: -abs(r["value"]),
                )[:CHART_ROWS]
                title = f"Share{of} by category"
    elif tool in ("top_activities", "find_activities"):
        rows = _share_rows(
            out.get("activities", []), lambda r: r["name"], lambda r: r["id"]
        )
        title = (
            f"Share{of} · largest activities"
            if tool == "top_activities"
            else f"Share{of} · matching activities"
        )
    elif tool == "assumptions":
        rows = _share_rows(
            out.get("largest", []),
            lambda r: f"{r['parameter']} ({r['activity']['name']})",
            lambda r: r["activity"]["id"],
        )
        title = f"Share{of} of the activity behind each assumption"
    elif tool == "sensitivity":
        kind = "change"
        for a in out.get("activities", []):
            for alt in a.get("alternatives", []):
                v = _num(alt.get("change_in_total"))
                if v is not None:
                    rows.append(
                        {
                            "label": f"{a['name']} → {alt['factor']}",
                            "activity_id": a["id"],
                            "value": v,
                            "text": f"{v * 100:+.1f}%",
                        }
                    )
        rows.sort(key=lambda r: -abs(r["value"]))
        rows = rows[:CHART_ROWS]
        title = f"Change in the total{of} if one factor is swapped"
    elif tool == "uncertainty":
        rows = _share_rows(
            [
                {**a, "share": a["share_of_the_spread"]}
                for a in out.get("widest_spread_first", [])
            ],
            lambda r: r["name"],
            lambda r: r["id"],
        )
        title = f"Share of the 95% range{of} · widest first"
    elif tool == "ghg_scopes":
        rows = _share_rows(out.get("rows", []), lambda r: r["ghg_scope"])
        title = f"Share{of} by GHG scope"
    else:
        return None
    rows = [r for r in rows if round(abs(r["value"]) * 1000) > 0]  # 0.0% 的行不画
    if not rows:
        return None
    return {"title": title, "kind": kind, "rows": rows}


def ask(
    session: Session,
    dp: Datapoint,
    result: LciaResult | None,
    question: str,
    llm: LLMClient,
    page: str | None = None,
    no_results: str = "",
) -> Answer:
    ctx = Context(session, dp, result, no_results)
    system = SYSTEM.format(
        page=PAGES.get(page or "", "a page of the study"),
        tools="\n".join(f"- {n} {t.args}: {t.description}" for n, t in TOOLS.items()),
        results=(
            f"Results exist. The default impact category is {ctx.default_code}. Impact categories (code: name): "
            + "; ".join(
                f"{c.category.code}: {c.category.name}" for c in result.categories
            )
            + "."
            if result
            else f"There are no results yet ({no_results}); the result tools will say so."
        ),
    )
    transcript: list[dict] = []
    steps: list[Step] = []
    tokens = 0
    bad_replies = 0
    charts: dict[
        str, dict
    ] = {}  # 工具名 → 它能画的图（同一个工具查了几次，用最后一次）
    for turn in range(MAX_STEPS + 1):
        last = turn == MAX_STEPS
        user = json.dumps(
            {
                "question": question,
                "tool_results_so_far": transcript,
                **(
                    {"instruction": "No more tools: answer now from the results above."}
                    if last
                    else {}
                ),
            },
            ensure_ascii=False,
        )
        try:
            reply, used = llm.complete_json(system, user)
        except LLMFormatError as e:
            # 真实模型偶尔回的不是 JSON（11/3 DeepSeek 实测遇到）：告诉它、再给一次机会；连续两次就放弃，不让整个提问报错
            tokens += e.tokens
            bad_replies += 1
            if bad_replies >= 2 or last:
                return Answer(GAVE_UP, [], steps, tokens)
            transcript.append(
                {
                    "error": "Your last reply was not one valid JSON object. Reply with exactly one JSON object."
                }
            )
            continue
        bad_replies = 0
        tokens += used
        if "answer" in reply or last:
            text = (
                str(reply.get("answer") or "").strip()
                or "I could not find an answer in this study."
            )
            ids = []
            for x in reply.get("activity_ids") or []:
                try:
                    ids.append(int(x))
                except (TypeError, ValueError):
                    continue
            cited = [
                (i, ctx.seen[i]) for i in dict.fromkeys(ids) if i in ctx.seen
            ]  # 只留工具结果里出现过的
            return Answer(text, cited, steps, tokens, pick_chart(question, charts))
        name = str(reply.get("tool") or "")
        args = reply.get("args") if isinstance(reply.get("args"), dict) else {}
        step = Step(name, args)
        steps.append(step)
        tool = TOOLS.get(name)
        if tool is None:
            step.error = f"Unknown tool '{name}'."
            transcript.append(
                {"tool": name, "error": f"{step.error} Use one of: {', '.join(TOOLS)}."}
            )
            continue
        try:
            output = tool.run(ctx, args)
        except (ToolError, ValueError, TypeError) as e:
            step.error = str(e)
            transcript.append({"tool": name, "args": args, "error": str(e)})
            continue
        transcript.append({"tool": name, "args": args, "result": output})
        drawn = chart_from(name, output)
        if drawn is not None:
            charts.pop(name, None)  # 重新插入：保持“最后查的在最后”
            charts[name] = drawn
    raise RuntimeError("unreachable")  # pragma: no cover
