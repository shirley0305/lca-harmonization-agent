"""导出标准数据集（M5，#12，FR-14、FR-15、FR-30、NFR-06）：每个 datapoint 一个 Excel（和同内容的 JSON）。

为什么自己定格式：系统是独立平台，不依赖 ADVISE 的上传模板；列名照通用的 LCA 结构（也和 ADVISE 页面的标签一致），
以后要对接某个模板，只改这个文件。

工作表：
- Summary：按 LCA 四步写的结果摘要——Goal & Scope、清单概况、各指标结果、热点、完整性说明、局限
- Activity Table：每条 flow 一行（阶段、过程、类型、数量、单位、类别、来源文件和行号、审核状态）
- LCIA：每条 flow 一行：选的因子（编号、名称、数据库、地区、单位）、单位换算和来源、每个指标的因子值和每功能单位结果
- Audit Log：每条 flow 的可追溯记录——Agent 的 Top-3（因子、置信度、理由）、最终选择、是否改了 Agent 的选择、谁、什么时间
- Change History：审计日志的每一条改动（前 → 后）

还没审核的行：导出前接口会先拒绝并给出条数（409），研究员确认后（allow_open）照样导出，但这些行标 “NOT REVIEWED”。
数值都来自 app/lcia.py 和 app/interpretation.py，这里不重新计算。
"""

import math
from datetime import UTC, datetime
from io import BytesIO
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.data_quality import activity_ratings
from app.api.mappings import audit_log, conversion_for, latest_suggestions
from app.dqr import DIMENSIONS, summarise
from app.ghg_scope import ghg_scope, label
from app.interpretation import interpret, tier1_of
from app.lcia import LciaResult, calculate
from app.models import (
    Datapoint,
    EfMapping,
    EmissionFactor,
    MappingStatus,
    SourceFile,
)
from app.uncertainty import analyse

NOT_REVIEWED = "NOT REVIEWED"

# 指标的短名字（列名用）；其他指标用代码
SHORT = {"gwp100": "GWP100", "ced_total": "CED", "recipe_h_water_use": "Water use"}

MISSING_TEXT = {
    "not_matched": "not matched to a factor",
    "not_reviewed": "factor not reviewed",
    "no_suitable_factor": "no suitable factor in the library",
    "no_quantity": "no quantity in the file",
    "unit_mismatch": "unit conversion missing",
    "no_value": "the factor has no value for this category",
}


def format_range(low: float, high: float) -> str:
    """12/15：95% 范围写成 “0.93 to 1.40”（不用像减号的 –；两头同样的小数位，和页面一致）。"""
    top = max(abs(low), abs(high))
    if top == 0:
        return "0 to 0"
    if top < 1e-3 or top >= 1e7:
        return f"{low:.4g} to {high:.4g}"
    decimals = min(6, max(0, 2 - math.floor(math.log10(top))))
    return f"{low:,.{decimals}f} to {high:,.{decimals}f}"


def unreviewed_count(session: Session, dp: Datapoint) -> int:
    """还没审核的 flow：没有映射，或映射还是待审（suggested）。"""
    result = calculate(session, dp)
    mappings = _mappings(session, [f.activity.id for f in result.flows])
    return sum(1 for f in result.flows if not _reviewed(mappings.get(f.activity.id)))


def _mappings(session: Session, activity_ids: list[int]) -> dict[int, EfMapping]:
    return {
        m.activity_id: m
        for m in session.scalars(
            select(EfMapping).where(EfMapping.activity_id.in_(activity_ids))
        )
    }


def _reviewed(m: EfMapping | None) -> bool:
    return m is not None and m.status != MappingStatus.SUGGESTED


def _status(m: EfMapping | None) -> str:
    if m is None:
        return "not matched"
    return {
        MappingStatus.APPROVED: "approved",
        MappingStatus.REJECTED: "no suitable factor",
        MappingStatus.SUGGESTED: "to review",
    }[m.status]


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:  # SQLite 读回来没有时区，其实是 UTC
        value = value.replace(tzinfo=UTC)
    return value.isoformat(timespec="seconds")


def build_export(session: Session, dp: Datapoint) -> dict[str, Any]:
    """整理导出内容（JSON 就是它；Excel 由 to_xlsx 按它写）。dp 的 Goal & Scope 必须完整。"""
    result = calculate(session, dp)
    codes = [c.category.code for c in result.categories]
    flows = result.flows
    mappings = _mappings(session, [f.activity.id for f in flows])
    suggestions = latest_suggestions(session, list(mappings.values()))
    factor_ids = {s.factor_id for ss in suggestions.values() for s in ss}
    factors = {
        f.id: f
        for f in session.scalars(
            select(EmissionFactor).where(EmissionFactor.id.in_(factor_ids))
        )
    }
    history = audit_log(dp.id, session)
    # 每个映射最后一次“做决定”的记录：谁、什么时间
    decisions: dict[int, Any] = {}
    for e in history:
        if e.entity == "ef_mapping" and e.action != "reopen":
            decisions[e.activity_id] = e
    stage_names = {s.id: s.name for s in dp.stages}
    files = {
        f.id: f.filename
        for f in session.scalars(
            select(SourceFile).where(SourceFile.datapoint_id == dp.id)
        )
    }

    quality = activity_ratings(session, dp, [f.activity for f in flows])

    activities, lcia, audit = [], [], []
    for f in flows:
        a = f.activity
        m = mappings.get(a.id)
        flag = None if _reviewed(m) else NOT_REVIEWED
        g = ghg_scope(a.raw_name, a.category, a.std_unit or a.unit, a.ghg_scope)
        base = {
            "activity_id": a.id,
            "stage": stage_names.get(a.stage_id) or a.stage,
            "process": result.process_names.get(a.process_id) or a.process,
            "flow": a.raw_name,
        }
        activities.append(
            base
            | {
                "type": a.flow_type,
                "quantity": a.quantity,
                "unit": a.unit,
                "standard_quantity": f.quantity,
                "standard_unit": f.unit,
                "category_tier1": tier1_of(a.category) if a.category else None,
                "category_tier2": a.category,
                "ghg_scope": label(g.code) if g else None,
                "source_file": files.get(a.source_file_id),
                "source_row": a.source_row,
            }
            | {f"dqr_{d}": quality[a.id][d].score for d in DIMENSIONS}
            | {
                "data_quality": {
                    d: {"score": r.score, "reason": r.reason, "by": r.by}
                    for d, r in quality[a.id].items()
                },
                "review_status": _status(m),
                "flag": flag,
            }
        )
        factor = f.factor
        conv = conversion_for(session, m, factor) if m and factor else None
        lcia.append(
            base
            | {
                "factor_code": factor.code if factor else None,
                "factor_name": factor.name if factor else None,
                "reference_product": factor.reference_product if factor else None,
                "database": (
                    f"{factor.source.name} {factor.source.version}" if factor else None
                ),
                # 手动录入因子的来源、专家推导因子的说明（NFR-06 可追溯）
                "factor_note": factor.derivation_note if factor else None,
                "geography": factor.geography if factor else None,
                "factor_unit": factor.unit if factor else None,
                "conversion_factor": f.conversion_factor,
                "conversion_source": conv.source if conv else None,
                "converted_quantity": f.converted_quantity,
                "allocation_share": f.allocation_share,
                "values": {
                    c: {
                        "factor_value": f.factor_values[c],
                        "result_per_fu": f.impacts[c],
                        "not_counted": MISSING_TEXT.get(f.missing.get(c, ""), None),
                    }
                    for c in codes
                },
                "review_status": _status(m),
                "flag": flag,
            }
        )
        decision = decisions.get(a.id)
        audit.append(
            base
            | {
                "agent_suggestions": [
                    {
                        "rank": s.rank,
                        "factor_code": factors[s.factor_id].code,
                        "factor_name": factors[s.factor_id].name,
                        "confidence": s.confidence,
                        "reason": s.reason,
                    }
                    for s in (suggestions.get(m.id, []) if m else [])
                ],
                "final_factor": f"{factor.code} {factor.name}" if factor else None,
                "no_suitable_factor": bool(m and m.no_suitable_factor),
                "changed_from_agent": bool(m and m.changed_from_agent),
                "review_status": _status(m),
                "reviewer": decision.actor if decision and _reviewed(m) else None,
                "reviewed_at": _iso(m.reviewed_at) if m else None,
                "flag": flag,
            }
        )

    return {
        "format": "ai-assisted-lca-platform/export",
        "version": 1,
        "exported_at": _iso(datetime.now(UTC)),
        "datapoint": {"id": dp.id, "name": dp.name, "project": dp.project.name},
        "summary": _summary(
            session, dp, result, mappings, factors_used=flows, quality=quality
        ),
        "activities": activities,
        "lcia": lcia,
        "audit": audit,
        "change_history": [
            {
                "at": _iso(e.at),
                "flow": e.activity,
                "action": e.action,
                "before": e.before,
                "after": e.after,
                "actor": e.actor,
            }
            for e in history
        ],
    }


def _quality_summary(result: LciaResult, quality) -> dict[str, Any] | None:
    """整份研究的 DQR（按 GWP100 的贡献加权；没选 GWP100 时用第一个指标）。"""
    codes = [c.category.code for c in result.categories]
    if not codes:
        return None
    code = "gwp100" if "gwp100" in codes else codes[0]
    dims = summarise(result, code, quality)
    return {"category": code, "scores": {d: v.score for d, v in dims.items()}}


def _uncertainty_summary(result: LciaResult, quality) -> dict[str, Any] | None:
    """95% 范围（FR-34；11/3 补：导出以前没有），指标同 DQR：GWP100，没选时第一个。"""
    codes = [c.category.code for c in result.categories]
    if not codes:
        return None
    code = "gwp100" if "gwp100" in codes else codes[0]
    if not any(f.impacts.get(code) for f in result.flows):
        return None  # 还没有算进结果的 flow
    u = analyse(result, code, quality)
    unit = next(c.category.unit for c in result.categories if c.category.code == code)
    return {
        "category": code,
        "unit": unit,
        "per_functional_unit": u.total,
        "low_2_5": u.low,
        "high_97_5": u.high,
        "runs": u.runs,
        "method": "Monte Carlo over each flow's data quality scores (ecoinvent pedigree); "
        "the factors' own uncertainty is not included.",
    }


def _basis(a: dict) -> str:
    return f" {a['basis']}" if a["basis"] else ""


def _summary(
    session, dp, result: LciaResult, mappings, factors_used, quality
) -> dict[str, Any]:
    statuses: dict[str, int] = {}
    for f in result.flows:
        s = _status(mappings.get(f.activity.id))
        statuses[s] = statuses.get(s, 0) + 1
    per_stage: dict[str, int] = {}
    names = {s.id: s.name for s in dp.stages}
    for f in result.flows:
        n = names.get(f.activity.stage_id, "No stage")
        per_stage[n] = per_stage.get(n, 0) + 1

    results, hotspots, completeness = [], [], []
    for c in result.categories:
        code = c.category.code
        results.append(
            {
                "code": code,
                "method": c.category.method,
                "name": c.category.name,
                "unit": c.category.unit,
                "total": c.total,
                "per_functional_unit": c.per_fu,
                "flows_with_value": c.coverage.with_value,
                "flows": c.coverage.flows,
                "coverage": c.coverage.share,
            }
        )
        it = interpret(result, code, top=5)
        hotspots.append(
            {
                "code": code,
                "unit": c.category.unit,
                "by_stage_and_tier1": [
                    {"stage": h.stage, "category": h.category, "per_fu": h.value}
                    for h in sorted(it.tier1_cells, key=lambda h: -h.value)
                ],
                "top_contributors": [
                    {
                        "flow": t.flow.activity.raw_name,
                        "stage": t.stage,
                        "per_fu": t.value,
                        "share": t.share,
                    }
                    for t in it.contributors
                ],
            }
        )
        completeness.append(
            {
                "code": code,
                "not_counted": {
                    MISSING_TEXT[r]: [f.activity.raw_name for f, _ in fl]
                    for r, fl in it.missing.items()
                },
            }
        )

    sources = sorted({f.factor.source.name for f in factors_used if f.factor})
    limitations = [
        (
            "Linear attributional model: impact = quantity × unit conversion × factor"
            " value, summed and divided by the reference amount; no matrix inversion."
        ),
        (
            "Only factors approved by a researcher are counted; flows without a value"
            " are listed under completeness and are never counted as zero."
        ),
        (
            "SEFR and literature factors only provide GWP; other impact categories"
            " cover only flows matched to ecoinvent factors."
        ),
    ]
    allocations = [
        {
            "stage": st.name,
            "amount": st.allocation_amount,
            "total": st.allocation_total,
            "basis": st.allocation_basis,
            "share": st.allocation_share,
        }
        for st in dp.stages
        if st.allocation_amount is not None and st.allocation_total
    ]
    for a in allocations:
        limitations.append(
            f"'{a['stage']}' holds organisation-level totals; only a share of"
            f" {a['amount']:g} / {a['total']:g}{_basis(a)} ({a['share']:.4%})"
            " is counted for this study."
        )
    if "ecoinvent" in sources:
        limitations.append(
            "Contains ecoinvent data, which is licensed: do not share this file "
            "outside the licence holder's organisation."
        )
    if statuses.get("to review") or statuses.get("not matched"):
        limitations.append(
            "Some flows were not reviewed when this file was exported (flagged "
            f"'{NOT_REVIEWED}'); the results are incomplete."
        )
    return {
        "goal_and_scope": {
            "goal": dp.goal,
            "functional_unit": dp.functional_unit,
            "reference_amount": dp.reference_amount,
            "reference_unit": dp.reference_unit,
            "system_boundary": [s.name for s in dp.stages],
            "allocation": allocations,
            "cut_off_rule": dp.cut_off_rule,
            "time_period": dp.time_period,
            "geography": dp.geography,
            "impact_categories": [c["name"] for c in results],
        },
        "inventory": {
            "flows": len(result.flows),
            "flows_per_stage": per_stage,
            "review_status": statuses,
            "factor_sources": sources,
        },
        "results": results,
        "hotspots": hotspots,
        "completeness": completeness,
        "data_quality": _quality_summary(result, quality),
        "uncertainty": _uncertainty_summary(result, quality),
        "limitations": limitations,
    }


# ---------- Excel ----------

HEADER = Font(bold=True)
TITLE = Font(bold=True, size=13)
FLAG_FILL = PatternFill("solid", fgColor="FFF2CC")  # 没审核的行：浅黄色


def _table(ws, header: list[str], rows: list[list[Any]], flag_col: int | None = None):
    ws.append(header)
    for cell in ws[ws.max_row]:
        cell.font = HEADER
    start = ws.max_row
    for r in rows:
        ws.append(r)
        if flag_col is not None and r[flag_col] == NOT_REVIEWED:
            for cell in ws[ws.max_row]:
                cell.fill = FLAG_FILL
    ws.freeze_panes = ws.cell(row=start + 1, column=1)
    for i, h in enumerate(header, start=1):
        width = max(
            [len(str(h))] + [len(str(r[i - 1])) for r in rows if r[i - 1] is not None]
        )
        ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 10), 60)


def to_xlsx(data: dict[str, Any]) -> bytes:
    wb = Workbook()
    _summary_sheet(wb.active, data)
    s = data["summary"]
    codes = [r["code"] for r in s["results"]]

    ws = wb.create_sheet("Activity Table")
    cols = [
        "stage", "process", "flow", "type", "quantity", "unit", "standard_quantity",
        "standard_unit", "category_tier1", "category_tier2", "ghg_scope", "source_file",
        "source_row", *(f"dqr_{d}" for d in DIMENSIONS), "review_status", "flag",
    ]  # fmt: skip
    _table(
        ws,
        [
            "GHG scope" if c == "ghg_scope" else c.replace("_", " ").capitalize()
            for c in cols
        ],
        [[r[c] for c in cols] for r in data["activities"]],
        flag_col=len(cols) - 1,
    )

    ws = wb.create_sheet("LCIA")
    cols = [
        "stage", "process", "flow", "factor_code", "factor_name", "reference_product",
        "database", "factor_note", "geography", "factor_unit", "conversion_factor",
        "conversion_source", "converted_quantity", "allocation_share",
    ]  # fmt: skip
    header = [c.replace("_", " ").capitalize() for c in cols]
    for r in s["results"]:
        name = SHORT.get(r["code"], r["code"])
        header += [
            f"{name} factor ({r['unit']} per factor unit)",
            f"{name} result ({r['unit']} per FU)",
            f"{name} not counted because",
        ]
    header += ["Review status", "Flag"]
    rows = []
    for r in data["lcia"]:
        row = [r[c] for c in cols]
        for code in codes:
            v = r["values"][code]
            row += [v["factor_value"], v["result_per_fu"], v["not_counted"]]
        rows.append(row + [r["review_status"], r["flag"]])
    _table(ws, header, rows, flag_col=len(header) - 1)

    ws = wb.create_sheet("Audit Log")
    header = ["Stage", "Flow"]
    for i in (1, 2, 3):
        header += [f"Agent #{i} factor", f"Agent #{i} confidence", f"Agent #{i} reason"]
    header += [
        "Final factor", "No suitable factor", "Changed from agent", "Review status",
        "Reviewer", "Reviewed at (UTC)", "Flag",
    ]  # fmt: skip
    rows = []
    for r in data["audit"]:
        row = [r["stage"], r["flow"]]
        by_rank = {s["rank"]: s for s in r["agent_suggestions"]}
        for i in (1, 2, 3):
            s_ = by_rank.get(i)
            row += (
                [
                    f"{s_['factor_code']} {s_['factor_name']}",
                    s_["confidence"],
                    s_["reason"],
                ]
                if s_
                else [None, None, None]
            )
        row += [
            r["final_factor"], r["no_suitable_factor"], r["changed_from_agent"],
            r["review_status"], r["reviewer"], r["reviewed_at"], r["flag"],
        ]  # fmt: skip
        rows.append(row)
    _table(ws, header, rows, flag_col=len(header) - 1)

    ws = wb.create_sheet("Change History")
    _table(
        ws,
        ["At (UTC)", "Flow", "Action", "Before", "After", "Actor"],
        [
            [
                e["at"],
                e["flow"],
                e["action"],
                _short(e["before"]),
                _short(e["after"]),
                e["actor"],
            ]
            for e in data["change_history"]
        ],
    )
    _number_formats(wb)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _number_formats(wb: Workbook) -> None:
    """小数显示得好读：特别小的用科学计数法，其他带千分位、最多 4 位小数（存的仍是完整数值）。"""
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, float):
                    small = 0 < abs(cell.value) < 1e-3
                    cell.number_format = "0.000E+00" if small else "#,##0.####"


def _short(change: dict | None) -> str | None:
    if not change:
        return None
    keep = {k: v for k, v in change.items() if k != "suggestions" and v is not None}
    return "; ".join(f"{k}: {v}" for k, v in keep.items())


def _summary_sheet(ws, data: dict[str, Any]) -> None:
    ws.title = "Summary"
    s = data["summary"]
    gs = s["goal_and_scope"]
    ws.column_dimensions["A"].width = 34
    for col in "BCDEF":
        ws.column_dimensions[col].width = 22

    def title(text):
        ws.append([])
        ws.append([text])
        ws.cell(row=ws.max_row, column=1).font = TITLE

    def pair(label, value):
        ws.append([label, value])
        ws.cell(row=ws.max_row, column=1).font = HEADER
        ws.cell(row=ws.max_row, column=2).alignment = Alignment(wrap_text=False)

    ws.append([f"LCA results — {data['datapoint']['name']}"])
    ws.cell(row=1, column=1).font = Font(bold=True, size=15)
    pair("Project", data["datapoint"]["project"])
    pair("Exported at (UTC)", data["exported_at"])

    title("1. Goal and scope")
    pair("Goal", gs["goal"])
    pair("Functional unit", gs["functional_unit"])
    pair("Reference flow", f"{gs['reference_amount']:g} {gs['reference_unit']}")
    pair("System boundary", " → ".join(gs["system_boundary"]))
    pair("Cut-off rule", gs["cut_off_rule"])
    pair("Time period", gs["time_period"])
    pair("Geography", gs["geography"])
    pair("Impact categories", "; ".join(gs["impact_categories"]))
    for a in gs["allocation"]:
        pair(
            f"Allocation: {a['stage']}",
            f"{a['amount']:g} / {a['total']:g}{_basis(a)} = {a['share']:.4%}",
        )

    title("2. Inventory overview")
    inv = s["inventory"]
    pair("Flows", inv["flows"])
    for stage, n in inv["flows_per_stage"].items():
        pair(f"  {stage}", n)
    pair(
        "Review status", "; ".join(f"{k}: {v}" for k, v in inv["review_status"].items())
    )
    pair("Factor sources", ", ".join(inv["factor_sources"]))

    title("3. Results per impact category")
    ws.append(["Category", "Unit", "Per functional unit", "Total", "Coverage"])
    for cell in ws[ws.max_row]:
        cell.font = HEADER
    for r in s["results"]:
        ws.append(
            [
                f"{r['method']} — {r['name']}",
                r["unit"],
                r["per_functional_unit"],
                r["total"],
                f"{r['flows_with_value']} of {r['flows']} flows",
            ]
        )

    title("4. Hotspots (stage × Tier 1 category) and top contributors")
    for h in s["hotspots"]:
        ws.append([SHORT.get(h["code"], h["code"]), f"{h['unit']} per FU"])
        ws.cell(row=ws.max_row, column=1).font = HEADER
        for c in h["by_stage_and_tier1"]:
            ws.append([f"  {c['stage']} / {c['category']}", c["per_fu"]])
        for t in h["top_contributors"]:
            ws.append([f"  Top: {t['flow']}", t["per_fu"], f"{t['share']:.1%}"])

    title("5. Completeness")
    for c in s["completeness"]:
        if not c["not_counted"]:
            pair(SHORT.get(c["code"], c["code"]), "every flow has a value")
        for reason, flows in c["not_counted"].items():
            pair(f"{SHORT.get(c['code'], c['code'])}: {reason}", f"{len(flows)} flows")

    dq = s["data_quality"]
    if dq:
        pair(
            f"Data quality (1 best – 5 worst, weighted by {SHORT.get(dq['category'], dq['category'])})",
            "; ".join(
                f"{d}: {v:.1f}" if v is not None else f"{d}: n/a"
                for d, v in dq["scores"].items()
            ),
        )

    un = s.get("uncertainty")
    if un:
        pair(
            f"95% range ({SHORT.get(un['category'], un['category'])}, {un['unit']} per FU)",
            f"{format_range(un['low_2_5'], un['high_97_5'])} ({un['runs']:,} runs; {un['method']})",
        )

    title("6. Limitations")
    for text in s["limitations"]:
        ws.append([f"• {text}"])
