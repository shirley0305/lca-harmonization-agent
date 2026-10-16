"""把抽取出的 Matrix 存进一个 datapoint（#7 第二部分）：source_file → 阶段 / 过程 → 活动 → 过程链。

和 matrix_extract 分工：那边只“读出来”（不碰数据库），这里只“存进去”。
不 commit：由调用方（接口）决定什么时候提交，出错时整次导入一起撤销。

阶段怎么对应（Project 文档 00 的决定，10/16）：
- datapoint 的 Goal & Scope 还没有阶段 → 直接采用文件里的阶段（研究员不用再输一遍）
- 已经有阶段 → 按名字对应（不分大小写）；对应不上的活动照样存，stage_id 为空，并给出警告，
  不自动改研究员定义好的系统边界
"""

from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.matrix_extract import MatrixExtraction
from app.models import (
    Activity,
    Datapoint,
    LifeCycleStage,
    Process,
    ProcessLink,
    SourceFile,
    SourceKind,
)


@dataclass
class ImportSummary:
    source_file_id: int
    sheet: str
    activities: int
    links: int
    stages: list[str]
    stages_adopted: bool  # True = 文件里的阶段被写进了 Goal & Scope
    unmatched_stages: list[str] = field(default_factory=list)
    reference_flow: dict | None = None
    empty_rows: int = 0
    warnings: list[str] = field(default_factory=list)


def import_matrix(
    session: Session, dp: Datapoint, filename: str, extraction: MatrixExtraction
) -> ImportSummary:
    ref = extraction.reference_flow
    reference = (
        {"name": ref.name, "unit": ref.unit, "conversion_factor": ref.conversion_factor}
        if ref
        else None
    )
    source = SourceFile(
        datapoint_id=dp.id,
        filename=filename,
        kind=SourceKind.MATRIX,
        profile={
            "layout": "iso_matrix",
            "sheet": extraction.sheet,
            "header_row": extraction.header_row,
            "reference_flow": reference,
        },
    )
    session.add(source)

    # ---- 阶段 ----
    adopted = not dp.stages
    if adopted:
        dp.stages = [
            LifeCycleStage(name=name, seq=i)
            for i, name in enumerate(extraction.stages, start=1)
        ]
    session.flush()  # 拿到 source.id 和新阶段的 id
    by_name = {s.name.lower(): s for s in dp.stages}
    unmatched = [s for s in extraction.stages if s.lower() not in by_name]

    # ---- 过程：ISO 表里一个阶段 = 一个过程；同名过程已存在（之前导入过）就复用 ----
    processes = {
        p.name.lower(): p
        for p in session.scalars(select(Process).where(Process.datapoint_id == dp.id))
    }
    next_seq = (
        session.scalar(
            select(func.max(Process.seq)).where(Process.datapoint_id == dp.id)
        )
        or 0
    )
    for name in extraction.stages:
        if name.lower() not in processes:
            next_seq += 1
            stage = by_name.get(name.lower())
            process = Process(
                datapoint_id=dp.id,
                stage_id=stage.id if stage else None,
                name=name,
                seq=next_seq,
            )
            session.add(process)
            processes[name.lower()] = process
    session.flush()

    # ---- 活动 ----
    for flow in extraction.flows:
        stage = by_name.get(flow.stage.lower())
        process = processes[flow.stage.lower()]
        session.add(
            Activity(
                datapoint_id=dp.id,
                source_file_id=source.id,
                source_row=flow.source_row,
                raw_name=flow.name,
                # 发给 LLM 之前的脱敏（去掉公司名等）在 #8 匹配因子时做；这里先原样
                name_scrubbed=flow.name,
                quantity=flow.quantity,
                unit=flow.unit,
                stage=flow.stage,
                process=flow.stage,
                stage_id=stage.id if stage else None,
                process_id=process.id,
                flow_type=flow.flow_type,
            )
        )

    # ---- 过程链 ----
    for link in extraction.links:
        session.add(
            ProcessLink(
                datapoint_id=dp.id,
                source_file_id=source.id,
                from_process_id=processes[link.from_stage.lower()].id,
                to_process_id=processes[link.to_stage.lower()].id,
                flow_name=link.flow_name,
                amount=link.amount,
                unit=link.unit,
            )
        )
    session.flush()

    warnings = list(extraction.warnings)
    if unmatched:
        warnings.append(
            "Stages in the file but not in the goal and scope: "
            + ", ".join(unmatched)
            + ". Their activities were imported without a stage."
        )
    return ImportSummary(
        source_file_id=source.id,
        sheet=extraction.sheet,
        activities=len(extraction.flows),
        links=len(extraction.links),
        stages=list(extraction.stages),
        stages_adopted=adopted,
        unmatched_stages=unmatched,
        reference_flow=reference,
        empty_rows=len(extraction.empty_rows),
        warnings=warnings,
    )
