"""因子匹配结果和审核（#8 显示建议，#9 审核页）。

GET   /api/v1/datapoints/{id}/mappings?sort=activity|attention
      每条有映射的活动一行：状态、预填的因子和它的置信度、最近一次运行的 Top-3（理由、置信度）、
      “没有合适因子”“没给出建议”标记、需要注意的原因（attention：没给出建议 / 没有合适因子 /
      置信度低 / 单位和因子不同）。sort=attention：需要看的排最前
PATCH /api/v1/mappings/{id}
      审核一行（FR-10）：accept 接受预填的 / choose 改选一个因子（Top-3 里的或因子库搜到的）/
      no_suitable 标“没有合适因子” / reopen 撤销审核，回到待审 /
      manual 手动录入一个因子（存进因子库，来源 Researcher-entered，见 app/manual_factor.py）并选上
POST  /api/v1/datapoints/{id}/mappings/confirm
      勾选的多行一起接受（FR-11）；已审核的、没有可接受内容的跳过
PUT / DELETE /api/v1/mappings/{id}/conversion
      活动单位 → 因子单位的换算（FR-07）：同一种量（kWh → MJ）按单位定义自动换算；
      不同的量（升柴油 → MJ）由研究员填系数和来源，这里保存 / 删除
GET   /api/v1/datapoints/{id}/audit-log
      这个 datapoint 的所有改动记录（FR-15）

每个改动映射的操作都在同一个事务里写 audit_log（见 app/audit.py）；
改了 Agent 第 1 名的决定同时写进纠错记忆（S2，见 app/agent/memory.py 和 app/api/memory.py）。
"""

from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.agent.match_graph import NO_SUGGESTION
from app.agent.memory import remember
from app.api.errors import api_error
from app.audit import record
from app.db import SessionDep
from app.manual_factor import ManualFactorIn, UnknownCategory, create_manual_factor
from app.models import (
    Activity,
    AuditLog,
    Datapoint,
    EfMapping,
    EmissionFactor,
    MappingStatus,
    MappingSuggestion,
    QualityFlag,
    UnitConversion,
)
from app.units import definition_factor, definition_source

router = APIRouter(prefix="/api/v1", tags=["mappings"])

# 置信度低于它就提醒研究员重点看。依据 10/18 全量评估（346 条有第 1 名的活动）：
# 置信度 ≥ 0.9 的第 1 名有 83% 和专家一致；0.8–0.9 只有 47%，更低的 21–38%。
# 所以 0.9 以下的都值得看一眼——这样会标出约 6 成的行，但能覆盖约 85% 的错误
LOW_CONFIDENCE = 0.9

# attention 的原因（前端据此高亮、显示提示）
NO_SUGGESTION_REASON = "no_suggestion"  # 请求失败，没有建议
LOW_CONFIDENCE_REASON = "low_confidence"
NO_SUITABLE_REASON = "no_suitable_factor"  # Agent 说没有合适的，研究员要确认或去搜索
# 活动的单位和因子不同，又没有换算（不是同一种量，研究员还没填系数）（FR-07）
UNIT_MISMATCH_REASON = "unit_mismatch"


class FactorOut(BaseModel):
    id: int
    code: str
    name: str
    unit: str
    geography: str | None
    source: str


class SuggestionOut(BaseModel):
    rank: int
    confidence: float
    reason: str
    factor: FactorOut


class ConversionOut(BaseModel):
    from_unit: str  # 活动的单位
    to_unit: str  # 因子的单位
    factor: float  # 1 from_unit = factor to_unit
    source: str  # 来源或假设
    automatic: bool  # True = 按单位定义自动换算；False = 研究员填的


class MappingOut(BaseModel):
    id: int
    activity_id: int
    status: str  # suggested 待审 / approved 已接受因子 / rejected 已确认没有合适因子
    no_suitable_factor: bool
    no_suggestion: bool  # 请求失败、没给出建议
    changed_from_agent: bool  # 最终选择和 Agent 的第 1 名不同
    reviewed_at: datetime | None
    chosen: FactorOut | None
    confidence: float | None  # 预填因子的置信度（研究员从因子库搜来的没有）
    attention: list[str]  # 需要重点看的原因；已审核的行只会有 unit_mismatch
    suggestions: list[SuggestionOut]  # 最近一次运行的 Top-3
    unit: str | None  # 活动的单位（标准化后的；认不出时是原写法）
    conversion: ConversionOut | None  # 单位和因子不同时的换算；相同或缺换算时为空
    converted_quantity: float | None  # 换算成因子单位后的数量；缺换算时为空


def factor_out(f: EmissionFactor) -> FactorOut:
    return FactorOut(
        id=f.id,
        code=f.code,
        name=f.name,
        unit=f.unit,
        geography=f.geography,
        source=f.source.name,
    )


def _utc(value: datetime | None) -> datetime | None:
    # SQLite 读回来的时间没有时区（其实是 UTC），补上，前端才不会差 8 小时
    if value is None or value.tzinfo:
        return value
    return value.replace(tzinfo=UTC)


def latest_suggestions(
    session: Session, mappings: list[EfMapping]
) -> dict[int, list[MappingSuggestion]]:
    """每个映射最近一次运行的 Top-3（以前运行的建议留着做记录，不显示）。"""
    ids = [m.id for m in mappings]
    latest = dict(
        session.execute(
            select(
                MappingSuggestion.mapping_id, func.max(MappingSuggestion.agent_run_id)
            )
            .where(MappingSuggestion.mapping_id.in_(ids))
            .group_by(MappingSuggestion.mapping_id)
        ).all()
    )
    return {
        m.id: [s for s in m.suggestions if s.agent_run_id == latest.get(m.id)]
        for m in mappings
    }


def activity_unit(a: Activity) -> tuple[float | None, str | None]:
    """活动的数量和单位：优先用标准化后的；单位认不出时用原写法。"""
    if a.std_unit:
        return a.std_quantity, a.std_unit
    return a.quantity, a.unit


def conversion_for(
    session: Session, m: EfMapping, chosen: EmissionFactor | None
) -> ConversionOut | None:
    """这一行的单位换算。研究员填过、且单位还对得上的优先；否则按单位定义；都没有返回 None。"""
    _, unit = activity_unit(m.activity)
    if chosen is None or unit is None or unit == chosen.unit:
        return None
    if m.unit_conversion_id is not None:
        uc = session.get(UnitConversion, m.unit_conversion_id)
        # 换过因子后旧的换算就对不上了（单位不同），不再使用
        if uc is not None and (uc.from_unit, uc.to_unit) == (unit, chosen.unit):
            return ConversionOut(
                from_unit=uc.from_unit,
                to_unit=uc.to_unit,
                factor=uc.factor,
                source=uc.source_or_assumption,
                automatic=False,
            )
    factor = definition_factor(unit, chosen.unit)
    if factor is None:
        return None
    return ConversionOut(
        from_unit=unit,
        to_unit=chosen.unit,
        factor=factor,
        source=definition_source(unit, chosen.unit, factor),
        automatic=True,
    )


def _rows(session: Session, mappings: list[EfMapping]) -> list[MappingOut]:
    if not mappings:
        return []
    latest = latest_suggestions(session, mappings)
    flagged = set(
        session.scalars(
            select(QualityFlag.activity_id).where(
                QualityFlag.activity_id.in_([m.activity_id for m in mappings]),
                QualityFlag.type == NO_SUGGESTION,
            )
        )
    )
    wanted = {m.chosen_factor_id for m in mappings} | {
        s.factor_id for ss in latest.values() for s in ss
    }
    factors = {
        f.id: f
        for f in session.scalars(
            select(EmissionFactor).where(EmissionFactor.id.in_(wanted))
        )
    }
    out = []
    for m in mappings:
        suggestions = latest[m.id]
        chosen = factors.get(m.chosen_factor_id)
        confidence = next(
            (s.confidence for s in suggestions if s.factor_id == m.chosen_factor_id),
            None,
        )
        no_suggestion = m.activity_id in flagged
        attention = []
        if m.status == MappingStatus.SUGGESTED:
            if no_suggestion:
                attention.append(NO_SUGGESTION_REASON)
            elif m.no_suitable_factor:
                attention.append(NO_SUITABLE_REASON)
            elif confidence is not None and confidence < LOW_CONFIDENCE:
                attention.append(LOW_CONFIDENCE_REASON)
        quantity, unit = activity_unit(m.activity)
        conversion = conversion_for(session, m, chosen)
        converted = None
        if chosen is not None and quantity is not None:
            if unit == chosen.unit:
                converted = quantity
            elif conversion is not None:
                converted = quantity * conversion.factor
        if chosen is not None and unit != chosen.unit and conversion is None:
            # 已审核的行也提醒：没有换算就算不出结果
            attention.append(UNIT_MISMATCH_REASON)
        out.append(
            MappingOut(
                id=m.id,
                activity_id=m.activity_id,
                status=m.status,
                no_suitable_factor=m.no_suitable_factor,
                no_suggestion=no_suggestion,
                changed_from_agent=m.changed_from_agent,
                reviewed_at=_utc(m.reviewed_at),
                chosen=factor_out(chosen) if chosen else None,
                confidence=confidence,
                attention=attention,
                suggestions=[
                    SuggestionOut(
                        rank=s.rank,
                        confidence=s.confidence,
                        reason=s.reason,
                        factor=factor_out(factors[s.factor_id]),
                    )
                    for s in suggestions
                ],
                unit=unit,
                conversion=conversion,
                converted_quantity=converted,
            )
        )
    return out


def _attention_first(row: MappingOut) -> tuple:
    """需要注意的 → 其他待审的 → 已审核的；同一组里待审的在前、置信度低的在前。"""
    return (
        not row.attention,
        row.status != MappingStatus.SUGGESTED,
        row.confidence if row.confidence is not None else -1.0,
        row.activity_id,
    )


@router.get("/datapoints/{datapoint_id}/mappings", response_model=list[MappingOut])
def list_mappings(
    datapoint_id: int,
    session: SessionDep,
    sort: Literal["activity", "attention"] = "activity",
):
    if session.get(Datapoint, datapoint_id) is None:
        return api_error(
            404, "datapoint_not_found", f"Datapoint {datapoint_id} not found."
        )
    mappings = list(
        session.scalars(
            select(EfMapping)
            .join(Activity)
            .where(Activity.datapoint_id == datapoint_id)
            .order_by(EfMapping.activity_id)
        )
    )
    rows = _rows(session, mappings)
    if sort == "attention":
        rows.sort(key=_attention_first)
    return rows


# ---------- 审核 ----------


class ReviewIn(BaseModel):
    action: Literal["accept", "choose", "no_suitable", "reopen", "manual"]
    factor_id: int | None = None  # choose 时必填
    manual: ManualFactorIn | None = None  # manual 时必填：录入的因子


def _snapshot(m: EfMapping, session: Session) -> dict[str, Any]:
    chosen = (
        session.get(EmissionFactor, m.chosen_factor_id) if m.chosen_factor_id else None
    )
    conversion = conversion_for(session, m, chosen)
    return {
        "status": str(m.status),
        "chosen_factor_id": m.chosen_factor_id,
        "chosen_factor": f"{chosen.code} {chosen.name}" if chosen else None,
        "no_suitable_factor": m.no_suitable_factor,
        "conversion": (
            f"1 {conversion.from_unit} = {conversion.factor:g} {conversion.to_unit}"
            f" ({conversion.source})"
            if conversion
            else None
        ),
    }


def _decide(
    session: Session,
    m: EfMapping,
    action: str,
    factor_id: int | None = None,
    audit_action: str | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    """改一行并写审计日志（不 commit）。调用前已检查过操作是否可行。"""
    before = _snapshot(m, session)
    suggestions = latest_suggestions(session, [m])[m.id]
    agent_first = next((s.factor_id for s in suggestions if s.rank == 1), None)
    if action == "reopen":
        m.status = MappingStatus.SUGGESTED
        m.reviewed_at = None
        m.reviewer_id = None
    else:
        if action == "choose":
            m.chosen_factor_id, m.no_suitable_factor = factor_id, False
        elif action == "no_suitable":
            m.chosen_factor_id, m.no_suitable_factor = None, True
        # accept：保持预填的内容（一个因子，或 Agent 说的“没有合适因子”）
        m.status = (
            MappingStatus.REJECTED if m.no_suitable_factor else MappingStatus.APPROVED
        )
        m.changed_from_agent = m.chosen_factor_id != agent_first
        m.reviewed_at = datetime.now(UTC)
        m.reviewer_id = session.info.get("user_id")  # 谁审核的（登录用户；app/auth.py）
        # 研究员做了决定：“没给出建议”的问题已解决，“只补缺的”重新运行不会再碰它
        session.execute(
            delete(QualityFlag).where(
                QualityFlag.activity_id == m.activity_id,
                QualityFlag.type == NO_SUGGESTION,
            )
        )
        # 纠错记忆（S2）+ 同一活动用同一因子（FR-19）：记下研究员定的因子，以后同样的活动直接用（app/agent/memory.py）
        remember(session, m)
    after = _snapshot(m, session) | {"changed_from_agent": m.changed_from_agent}
    if extra:
        after |= extra
    after["suggestions"] = [
        {
            "rank": s.rank,
            "factor_id": s.factor_id,
            "confidence": s.confidence,
            "reason": s.reason,
        }
        for s in suggestions
    ]
    record(session, "ef_mapping", m.id, audit_action or action, before, after)


def _can_accept(m: EfMapping) -> bool:
    return m.chosen_factor_id is not None or m.no_suitable_factor


@router.patch("/mappings/{mapping_id}", response_model=MappingOut)
def review_mapping(mapping_id: int, body: ReviewIn, session: SessionDep):
    m = session.get(EfMapping, mapping_id)
    if m is None:
        return api_error(404, "mapping_not_found", f"Mapping {mapping_id} not found.")
    if body.action == "accept" and not _can_accept(m):
        return api_error(
            422,
            "nothing_to_accept",
            "This activity has no suggested factor; choose one or mark it as having no suitable factor.",
        )
    if body.action == "choose":
        if body.factor_id is None:
            return api_error(422, "factor_required", "Choose a factor.")
        if session.get(EmissionFactor, body.factor_id) is None:
            return api_error(
                422, "unknown_factor", f"Factor {body.factor_id} not found."
            )
    if body.action == "reopen" and m.status == MappingStatus.SUGGESTED:
        return api_error(
            409, "not_reviewed", "This activity has not been reviewed yet."
        )
    if body.action == "manual":
        if body.manual is None:
            return api_error(422, "manual_factor_required", "Enter the factor.")
        try:
            factor = create_manual_factor(session, body.manual)
        except UnknownCategory as e:
            session.rollback()
            return api_error(422, "unknown_category", f"Unknown impact category: {e}.")
        # 审计日志里记下录入的内容（名字、单位、每个指标的值、来源），和这次选择在同一条记录里
        entered = {
            "code": factor.code,
            "name": factor.name,
            "unit": factor.unit,
            "geography": factor.geography,
            "values": body.manual.values,
            "reference": factor.derivation_note,
        }
        _decide(session, m, "choose", factor.id, "manual", {"manual_factor": entered})
        session.commit()
        return _rows(session, [m])[0]
    _decide(session, m, body.action, body.factor_id)
    session.commit()
    return _rows(session, [m])[0]


class ConfirmIn(BaseModel):
    mapping_ids: list[int] = Field(min_length=1)


class ConfirmOut(BaseModel):
    confirmed: int
    skipped: list[int]  # 已审核过的、或没有可接受内容（没给出建议）的


@router.post("/datapoints/{datapoint_id}/mappings/confirm", response_model=ConfirmOut)
def confirm_mappings(datapoint_id: int, body: ConfirmIn, session: SessionDep):
    if session.get(Datapoint, datapoint_id) is None:
        return api_error(
            404, "datapoint_not_found", f"Datapoint {datapoint_id} not found."
        )
    ids = set(body.mapping_ids)
    mappings = list(
        session.scalars(
            select(EfMapping)
            .join(Activity)
            .where(EfMapping.id.in_(ids), Activity.datapoint_id == datapoint_id)
            .order_by(EfMapping.id)
        )
    )
    missing = ids - {m.id for m in mappings}
    if missing:  # 有一条不对就整批不做，免得只做了一半
        return api_error(
            422,
            "mapping_not_in_datapoint",
            f"Mappings {sorted(missing)} are not in datapoint {datapoint_id}.",
        )
    confirmed, skipped = 0, []
    for m in mappings:
        if m.status != MappingStatus.SUGGESTED or not _can_accept(m):
            skipped.append(m.id)
            continue
        _decide(session, m, "accept", audit_action="batch_accept")
        confirmed += 1
    session.commit()
    return ConfirmOut(confirmed=confirmed, skipped=skipped)


# ---------- 审计日志 ----------


class AuditOut(BaseModel):
    id: int
    entity: str  # ef_mapping / activity
    entity_id: int
    activity_id: int
    activity: str  # 活动名，方便阅读
    action: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    actor: str
    at: datetime


@router.get("/datapoints/{datapoint_id}/audit-log", response_model=list[AuditOut])
def audit_log(datapoint_id: int, session: SessionDep):
    if session.get(Datapoint, datapoint_id) is None:
        return api_error(
            404, "datapoint_not_found", f"Datapoint {datapoint_id} not found."
        )
    activities = {
        a.id: a.raw_name
        for a in session.scalars(
            select(Activity).where(Activity.datapoint_id == datapoint_id)
        )
    }
    mapping_activity = dict(
        session.execute(
            select(EfMapping.id, EfMapping.activity_id).where(
                EfMapping.activity_id.in_(activities)
            )
        ).all()
    )
    entries = session.scalars(
        select(AuditLog)
        .where(
            or_(
                (AuditLog.entity == "ef_mapping")
                & AuditLog.entity_id.in_(mapping_activity),
                (AuditLog.entity == "activity") & AuditLog.entity_id.in_(activities),
            )
        )
        .order_by(AuditLog.at, AuditLog.id)
    )
    out = []
    for e in entries:
        activity_id = (
            mapping_activity[e.entity_id] if e.entity == "ef_mapping" else e.entity_id
        )
        out.append(
            AuditOut(
                id=e.id,
                entity=e.entity,
                entity_id=e.entity_id,
                activity_id=activity_id,
                activity=activities[activity_id],
                action=e.action,
                before=e.before,
                after=e.after,
                actor=e.actor,
                at=_utc(e.at),
            )
        )
    return out


# ---------- 单位换算（FR-07）----------


class ConversionIn(BaseModel):
    factor: float = Field(gt=0)  # 1 个活动单位 = 多少个因子单位
    source: str = Field(min_length=3, max_length=500)  # 来源或假设，必须写


@router.put("/mappings/{mapping_id}/conversion", response_model=MappingOut)
def set_conversion(mapping_id: int, body: ConversionIn, session: SessionDep):
    """研究员填换算：例如 1 l 柴油 = 35.9 MJ，来源写明出处。存成新的一行，旧的留作记录。"""
    m = session.get(EfMapping, mapping_id)
    if m is None:
        return api_error(404, "mapping_not_found", f"Mapping {mapping_id} not found.")
    chosen = (
        session.get(EmissionFactor, m.chosen_factor_id) if m.chosen_factor_id else None
    )
    _, unit = activity_unit(m.activity)
    if chosen is None:
        return api_error(
            422, "no_factor", "Choose a factor before adding a conversion."
        )
    if unit is None:
        return api_error(422, "no_unit", "The activity has no unit to convert from.")
    if unit == chosen.unit:
        return api_error(
            422, "same_unit", "The activity and the factor already use the same unit."
        )
    if definition_factor(unit, chosen.unit) is not None:
        return api_error(
            422,
            "converted_by_definition",
            f"{unit} → {chosen.unit} is converted automatically by the unit definition.",
        )
    before = _snapshot(m, session)
    uc = UnitConversion(
        from_unit=unit,
        to_unit=chosen.unit,
        factor=body.factor,
        source_or_assumption=body.source.strip(),
    )
    session.add(uc)
    session.flush()  # 先拿到新换算的 id
    m.unit_conversion_id = uc.id
    record(session, "ef_mapping", m.id, "set_conversion", before, _snapshot(m, session))
    session.commit()
    return _rows(session, [m])[0]


@router.delete("/mappings/{mapping_id}/conversion", response_model=MappingOut)
def remove_conversion(mapping_id: int, session: SessionDep):
    m = session.get(EfMapping, mapping_id)
    if m is None:
        return api_error(404, "mapping_not_found", f"Mapping {mapping_id} not found.")
    if m.unit_conversion_id is None:
        return api_error(404, "conversion_not_found", "This row has no conversion.")
    before = _snapshot(m, session)
    m.unit_conversion_id = None
    record(
        session, "ef_mapping", m.id, "remove_conversion", before, _snapshot(m, session)
    )
    session.commit()
    return _rows(session, [m])[0]
