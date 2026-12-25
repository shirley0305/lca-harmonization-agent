"""删除一份研究（datapoint）和它的全部数据（12/15，用户：测试数据删不掉，列表越来越乱）。

只有管理员能删，而且要输入研究名称确认（接口里检查）。删除写进审计日志（audit_log 没有外键，记录会留下）；
llm_call 也没有外键，调用记录照样保留（成本统计不丢）。因子库、纠错记忆不属于某份研究，不动。

删除顺序按外键：先删引用别人的行，再删被引用的行。
"""

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import (
    Activity,
    AgentRun,
    AskConversation,
    AskFeedback,
    AskTurn,
    Datapoint,
    DatapointImpactCategory,
    EfMapping,
    LifeCycleStage,
    MappingSuggestion,
    Process,
    ProcessLink,
    QualityFlag,
    Scenario,
    SourceFile,
    UnitConversion,
)


def delete_mappings(session: Session, activity_ids) -> None:
    """删掉这些活动的因子映射、Agent 建议和映射用到的单位换算（activity_ids 是一个 select）。"""
    mappings = select(EfMapping.id).where(EfMapping.activity_id.in_(activity_ids))
    conversions = [
        c
        for c in session.scalars(
            select(EfMapping.unit_conversion_id).where(
                EfMapping.activity_id.in_(activity_ids),
                EfMapping.unit_conversion_id.is_not(None),
            )
        )
    ]
    session.execute(
        delete(MappingSuggestion).where(MappingSuggestion.mapping_id.in_(mappings))
    )
    session.execute(delete(EfMapping).where(EfMapping.activity_id.in_(activity_ids)))
    if conversions:
        session.execute(
            delete(UnitConversion).where(UnitConversion.id.in_(conversions))
        )


def delete_datapoint(session: Session, dp: Datapoint) -> dict[str, int]:
    """删掉研究和它的全部数据。返回各类删了多少（写进审计日志）。不 commit，由接口决定。"""
    activities = select(Activity.id).where(Activity.datapoint_id == dp.id)
    counts = {
        "activities": session.scalar(
            select(func.count())
            .select_from(Activity)
            .where(Activity.datapoint_id == dp.id)
        )
        or 0,
        "reviewed": session.scalar(
            select(func.count())
            .select_from(EfMapping)
            .join(Activity, Activity.id == EfMapping.activity_id)
            .where(Activity.datapoint_id == dp.id, EfMapping.reviewed_at.is_not(None))
        )
        or 0,
        "files": session.scalar(
            select(func.count())
            .select_from(SourceFile)
            .where(SourceFile.datapoint_id == dp.id)
        )
        or 0,
    }
    delete_mappings(session, activities)
    session.execute(delete(QualityFlag).where(QualityFlag.activity_id.in_(activities)))
    session.execute(delete(Activity).where(Activity.datapoint_id == dp.id))
    session.execute(delete(ProcessLink).where(ProcessLink.datapoint_id == dp.id))
    session.execute(delete(Process).where(Process.datapoint_id == dp.id))
    session.execute(delete(SourceFile).where(SourceFile.datapoint_id == dp.id))
    session.execute(delete(AgentRun).where(AgentRun.datapoint_id == dp.id))
    session.execute(delete(Scenario).where(Scenario.datapoint_id == dp.id))
    session.execute(delete(AskFeedback).where(AskFeedback.datapoint_id == dp.id))
    conversations = select(AskConversation.id).where(
        AskConversation.datapoint_id == dp.id
    )
    session.execute(delete(AskTurn).where(AskTurn.conversation_id.in_(conversations)))
    session.execute(
        delete(AskConversation).where(AskConversation.datapoint_id == dp.id)
    )
    session.execute(
        delete(DatapointImpactCategory).where(
            DatapointImpactCategory.datapoint_id == dp.id
        )
    )
    session.execute(delete(LifeCycleStage).where(LifeCycleStage.datapoint_id == dp.id))
    session.delete(dp)
    return counts
