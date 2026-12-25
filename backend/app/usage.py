"""使用指标（12/23，11 号计划的 JD 补项“业务指标”）：研究员真正用的时候，Agent 的建议被采纳了多少。

和 AI evaluation 页其他卡片的区别：那些是评估脚本和专家答案比（固定数字，描述 Agent 的能力）；
这里是从**这个系统里保存的审核决定**现算（所有研究，随审核实时变化），描述“实际用得怎样”。

算什么（只用已有的表，不加新表）：
- 每条做过决定的映射（approved / rejected）按结果分四类：留用 Agent 第 1 名、改选第 2 / 3 名、
  搜索或手动录入了别的因子、确认没有合适因子。“第 1 名”是最近一次运行的 Top-3（同审核页）
- 按第 1 名的置信度分三档（同 Match & review 的分组：≥0.9 / 0.8–0.9 / <0.8），每档第 1 名被留用的比例
  → 检验审核分流的门槛在真实使用中站不站得住，可以和校准卡片（和专家比）对照
- 审计日志：批量确认（审核页 Accept selected、问答里确认的提议）占决定的比例；重新打开的次数；
  一条一条审的行每行大约用多久——同一个人相邻两次决定的间隔，超过 15 分钟当休息，不算；取中位数

不含活动名、因子名，只有计数和比例。
"""

from statistics import median

from sqlalchemy import distinct, func, select
from sqlalchemy.orm import Session

from app.models import (
    Activity,
    AuditLog,
    EfMapping,
    MappingStatus,
    MappingSuggestion,
)

QUICK, CHECK = (
    0.9,
    0.8,
)  # 和审核页的三档一致（mappings.LOW_CONFIDENCE、前端 CHECK_CONFIDENCE）
BREAK_SECONDS = 15 * 60  # 相邻两次决定隔得比这长 = 中间休息了，不算审核用时
SINGLE = {"accept", "choose", "no_suitable", "manual"}  # 一条一条做的决定
BATCH = {"batch_accept", "ask_accept"}  # 一次确认好多条
REOPEN = {"reopen", "ask_undo"}
DECIDED = (MappingStatus.APPROVED, MappingStatus.REJECTED)
OUTCOMES = ("kept_first", "picked_other", "searched_or_entered", "no_suitable")


def _band(confidence: float) -> str:
    if confidence >= QUICK:
        return "quick"
    return "compare" if confidence >= CHECK else "careful"


def _outcomes(
    session: Session,
) -> tuple[dict[str, int], dict[str, dict[str, int]], int]:
    # 一次查出每条已决定映射的结果和最近一次运行的 Top-3（不逐条查：审核多了也只是三次查询）
    decided = session.execute(
        select(
            EfMapping.id, EfMapping.chosen_factor_id, EfMapping.no_suitable_factor
        ).where(EfMapping.status.in_(DECIDED))
    ).all()
    latest = (
        select(
            MappingSuggestion.mapping_id,
            func.max(MappingSuggestion.agent_run_id).label("run"),
        )
        .join(EfMapping, EfMapping.id == MappingSuggestion.mapping_id)
        .where(EfMapping.status.in_(DECIDED))
        .group_by(MappingSuggestion.mapping_id)
        .subquery()
    )
    tops: dict[int, dict[int, MappingSuggestion]] = {}
    for s in session.scalars(
        select(MappingSuggestion).join(
            latest,
            (MappingSuggestion.mapping_id == latest.c.mapping_id)
            & (MappingSuggestion.agent_run_id == latest.c.run),
        )
    ):
        tops.setdefault(s.mapping_id, {})[s.rank] = s
    counts = dict.fromkeys(OUTCOMES, 0)
    bands = {b: {"rows": 0, "kept_first": 0} for b in ("quick", "compare", "careful")}
    for mapping_id, chosen, no_suitable in decided:
        suggestions = tops.get(mapping_id, {})
        first = suggestions.get(1)
        if no_suitable:
            outcome = "no_suitable"
        elif first is not None and chosen == first.factor_id:
            outcome = "kept_first"
        elif chosen in {s.factor_id for s in suggestions.values()}:
            outcome = "picked_other"
        else:
            outcome = "searched_or_entered"
        counts[outcome] += 1
        if first is not None:
            band = bands[_band(first.confidence)]
            band["rows"] += 1
            band["kept_first"] += outcome == "kept_first"
    return counts, bands, len(decided)


def _audit(session: Session) -> dict:
    rows = session.execute(
        select(AuditLog.action, AuditLog.actor, AuditLog.at)
        .where(
            AuditLog.entity == "ef_mapping",
            AuditLog.action.in_(SINGLE | BATCH | REOPEN),
        )
        .order_by(AuditLog.actor, AuditLog.at, AuditLog.id)
    ).all()
    single = sum(a in SINGLE for a, _, _ in rows)
    batch = sum(a in BATCH for a, _, _ in rows)
    gaps: list[float] = []
    previous: dict[str, object] = {}
    for action, actor, at in rows:
        last = previous.get(actor)
        if action in SINGLE and last is not None:
            gap = (at - last).total_seconds()
            if 0 < gap <= BREAK_SECONDS:
                gaps.append(gap)
        if action in SINGLE | BATCH:
            previous[actor] = at
    return {
        "decisions": single + batch,
        "in_batches": batch,
        "reopened": sum(a in REOPEN for a, _, _ in rows),
        "seconds_per_single_row": round(median(gaps)) if gaps else None,
        "timed_rows": len(gaps),
    }


def usage(session: Session) -> dict:
    counts, bands, decided = _outcomes(session)
    studies = session.scalar(
        select(func.count(distinct(Activity.datapoint_id)))
        .join(EfMapping, EfMapping.activity_id == Activity.id)
        .where(EfMapping.status.in_(DECIDED))
    )
    waiting = session.scalar(
        select(func.count()).where(EfMapping.status == MappingStatus.SUGGESTED)
    )
    return {
        "decided_rows": decided,
        "studies": studies or 0,
        "waiting_rows": waiting or 0,
        "outcomes": counts,
        "by_group": bands,
        **_audit(session),
    }
