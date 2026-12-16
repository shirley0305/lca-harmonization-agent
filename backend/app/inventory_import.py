"""把抽取出的 Matrix 存进一个 datapoint（#7 第二部分）：source_file → 阶段 / 过程 → 活动 → 过程链。

和 matrix_extract 分工：那边只“读出来”（不碰数据库），这里只“存进去”。
不 commit：由调用方（接口）决定什么时候提交，出错时整次导入一起撤销。

分摊（10/26）：活动清单（专业服务）的汇总表给了 合同人日 / 全公司年人日 → 存到对应阶段上
（LifeCycleStage.allocation_*），计算时这个阶段的活动乘上份额。阶段已经设过分摊、数字又不同 →
不覆盖研究员设的，给警告。

阶段怎么对应（Project 文档 00 的决定，10/16）：
- datapoint 的 Goal & Scope 还没有阶段 → 直接采用文件里的阶段（研究员不用再输一遍）
- 已经有阶段 → 按名字对应（不分大小写）；对应不上的活动照样存，stage_id 为空，并给出警告，
  不自动改研究员定义好的系统边界

同一个 datapoint 再次导入同名文件 = 研究员改了文件重新上传 → 先删掉上一次导入的活动和过程链，
再按新文件存（replaced=True）。上一次的活动如果已经审核过（有 ef_mapping），拒绝覆盖，
免得审核结果丢失。导错了文件可以整次删除（delete_import），规则相同。
"""

from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.matrix_extract import CALCULATION_SHEET, ISO_MATRIX, MatrixExtraction
from app.models import (
    Activity,
    Datapoint,
    EfMapping,
    LifeCycleStage,
    Process,
    ProcessLink,
    QualityFlag,
    SourceFile,
    SourceKind,
)
from app.report_extract import REPORT_TABLES
from app.study_delete import delete_mappings
from app.units import standardize


class ImportConflictError(Exception):
    """不能导入（如上一次导入的活动已审核过）。message 给用户看。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class ImportSummary:
    source_file_id: int
    sheet: str
    layout: str  # iso_matrix（矩阵）或 activity_list（活动清单）
    activities: int
    links: int
    stages: list[str]
    stages_adopted: bool  # True = 文件里的阶段被写进了 Goal & Scope
    replaced: bool = False  # True = 替换了同名文件的上一次导入
    unmatched_stages: list[str] = field(default_factory=list)
    reference_flow: dict | None = None
    # 文件给的分摊（阶段、量、总量、依据）；applied = 已经存到阶段上
    allocation: dict | None = None
    allocation_applied: bool = False
    empty_rows: int = 0
    warnings: list[str] = field(default_factory=list)


def _delete_files(session: Session, file_ids, conflict_message: str) -> None:
    """删掉这些 source_file 和它们带进来的活动、质量标记、过程链（替换和删除共用）。

    file_ids 是一个 select（选出要删的 source_file.id）。有活动已经被研究员审核过就拒绝，
    免得审核结果丢失；conflict_message 里的 {n} 换成已审核的条数。
    12/15 改：以前只要有 ef_mapping（包括 Agent 的建议、还没人审核）就拒绝，提示说 “26 条已有决定”，
    实际只审核了 10 条 → 现在只挡已审核的（reviewed_at 不为空），没审核的建议跟着活动一起删。
    """
    old_activities = select(Activity.id).where(Activity.source_file_id.in_(file_ids))
    reviewed = session.scalar(
        select(func.count())
        .select_from(EfMapping)
        .where(
            EfMapping.activity_id.in_(old_activities),
            EfMapping.reviewed_at.is_not(None),
        )
    )
    if reviewed:
        raise ImportConflictError(
            "import_has_reviews", conflict_message.format(n=reviewed)
        )
    # 先删引用别人的行，再删被引用的行（外键顺序）
    delete_mappings(session, old_activities)
    session.execute(
        delete(QualityFlag).where(QualityFlag.activity_id.in_(old_activities))
    )
    session.execute(delete(Activity).where(Activity.source_file_id.in_(file_ids)))
    session.execute(delete(ProcessLink).where(ProcessLink.source_file_id.in_(file_ids)))
    session.execute(delete(SourceFile).where(SourceFile.id.in_(file_ids)))


def _remove_previous_import(session: Session, dp: Datapoint, filename: str) -> bool:
    """删掉这个 datapoint 里同名文件上一次导入的东西。返回是否删了。"""
    old_files = select(SourceFile.id).where(
        SourceFile.datapoint_id == dp.id, SourceFile.filename == filename
    )
    if session.scalar(select(func.count()).select_from(old_files.subquery())) == 0:
        return False
    _delete_files(
        session,
        old_files,
        f"'{filename}' was imported before and {{n}} of its activities "
        "have been reviewed. Upload it under a new name instead.",
    )
    return True


def delete_import(session: Session, dp: Datapoint, source: SourceFile) -> int:
    """删除一次导入（研究员导错了文件）。返回删掉的活动条数。

    Goal & Scope 的阶段不动（那是研究员定的系统边界，哪怕当初是从这个文件采用的）；
    删完以后没人用的过程一起删掉。不 commit，由接口决定。
    """
    count = session.scalar(
        select(func.count())
        .select_from(Activity)
        .where(Activity.source_file_id == source.id)
    )
    _delete_files(
        session,
        select(SourceFile.id).where(SourceFile.id == source.id),
        f"{{n}} activities from '{source.filename}' have been reviewed, "
        "so this import cannot be deleted. Undo those reviews on the Match & review page first.",
    )
    session.flush()
    _remove_unused_processes(session, dp)
    return count


def list_imports(session: Session, dp: Datapoint) -> list[tuple[SourceFile, int]]:
    """这个 datapoint 导入过的文件（按导入顺序），每个带它的活动条数。"""
    counts = (
        select(Activity.source_file_id, func.count().label("n"))
        .group_by(Activity.source_file_id)
        .subquery()
    )
    rows = session.execute(
        select(SourceFile, func.coalesce(counts.c.n, 0))
        .outerjoin(counts, counts.c.source_file_id == SourceFile.id)
        .where(SourceFile.datapoint_id == dp.id)
        .order_by(SourceFile.id)
    )
    return [(f, n) for f, n in rows]


def _remove_unused_processes(session: Session, dp: Datapoint) -> None:
    """替换或删除导入后，已经没人用的过程（没有活动、也不在任何链上）删掉。"""
    used = (
        select(Activity.process_id)
        .where(Activity.datapoint_id == dp.id, Activity.process_id.is_not(None))
        .union(
            select(ProcessLink.from_process_id).where(
                ProcessLink.datapoint_id == dp.id
            ),
            select(ProcessLink.to_process_id).where(ProcessLink.datapoint_id == dp.id),
        )
    )
    session.execute(
        delete(Process).where(Process.datapoint_id == dp.id, Process.id.not_in(used))
    )


def import_matrix(
    session: Session, dp: Datapoint, filename: str, extraction: MatrixExtraction
) -> ImportSummary:
    replaced = _remove_previous_import(session, dp, filename)
    alloc = extraction.allocation
    allocation = (
        {
            "stage": alloc.stage,
            "amount": alloc.amount,
            "total": alloc.total,
            "basis": alloc.basis,
        }
        if alloc
        else None
    )
    ref = extraction.reference_flow
    reference = (
        {"name": ref.name, "unit": ref.unit, "conversion_factor": ref.conversion_factor}
        if ref
        else None
    )
    source = SourceFile(
        datapoint_id=dp.id,
        filename=filename,
        kind=(
            SourceKind.QUESTIONNAIRE
            if extraction.layout == CALCULATION_SHEET
            else SourceKind.REPORT
            if extraction.layout == REPORT_TABLES
            else SourceKind.MATRIX
        ),
        profile={
            "layout": extraction.layout,
            "sheet": extraction.sheet,
            "header_row": extraction.header_row,
            "reference_flow": reference,
            "columns": extraction.columns,  # 列映射（只有按映射读的表才有）
            "allocation": allocation,
            "derivation": extraction.derivation,  # 计算表的推算过程（第 6 项）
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

    # ---- 过程：矩阵版式一个阶段 = 一个过程；活动清单版式用文件里的 Process 列 ----
    # 同名过程已存在（之前导入过）就复用
    wanted: dict[str, tuple[str, str]] = {}  # 过程名（小写）→ (过程名, 所属阶段)
    if extraction.layout == ISO_MATRIX:  # 阶段链连的是阶段，没有活动的阶段也要有过程
        for name in extraction.stages:
            wanted.setdefault(name.lower(), (name, name))
    for flow in extraction.flows:
        wanted.setdefault(flow.process.lower(), (flow.process, flow.stage))
    for link in extraction.links:  # 计算表：链两端的过程（可能没有活动）也要有
        for name, stage_name in (
            (link.from_process, link.from_stage),
            (link.to_process, link.to_stage),
        ):
            if name:
                wanted.setdefault(name.lower(), (name, stage_name))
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
    for key, (name, stage_name) in wanted.items():
        stage = by_name.get(stage_name.lower())
        if key in processes:  # 复用的过程：按当前的 Goal & Scope 重新挂阶段
            processes[key].stage_id = stage.id if stage else None
        else:
            next_seq += 1
            process = Process(
                datapoint_id=dp.id,
                stage_id=stage.id if stage else None,
                name=name,
                seq=next_seq,
            )
            session.add(process)
            processes[key] = process
    session.flush()

    # ---- 活动（单位同时标准化，原单位保留）----
    unrecognised: Counter[str] = Counter()
    created: list[Activity] = []
    for flow in extraction.flows:
        std_quantity, std_unit = standardize(flow.quantity, flow.unit)
        if std_unit is None and flow.unit:
            unrecognised[flow.unit] += 1
        stage = by_name.get(flow.stage.lower())
        process = processes[flow.process.lower()]
        activity = Activity(
            datapoint_id=dp.id,
            source_file_id=source.id,
            source_row=flow.source_row,
            raw_name=flow.name,
            # 发给 LLM 之前的脱敏（去掉公司名等）在 #8 匹配因子时做；这里先原样
            name_scrubbed=flow.name,
            quantity=flow.quantity,
            unit=flow.unit,
            std_quantity=std_quantity,
            std_unit=std_unit,
            stage=flow.stage,
            process=flow.process,
            stage_id=stage.id if stage else None,
            process_id=process.id,
            flow_type=flow.flow_type,
        )
        session.add(activity)
        created.append(activity)
    session.flush()
    _flag_issues(session, extraction, created)

    # ---- 过程链 ----
    for link in extraction.links:
        session.add(
            ProcessLink(
                datapoint_id=dp.id,
                source_file_id=source.id,
                from_process_id=processes[
                    (link.from_process or link.from_stage).lower()
                ].id,
                to_process_id=processes[(link.to_process or link.to_stage).lower()].id,
                flow_name=link.flow_name,
                amount=link.amount,
                unit=link.unit,
            )
        )
    session.flush()
    if replaced:
        _remove_unused_processes(session, dp)

    warnings = list(extraction.warnings)
    applied = False
    if alloc is not None:
        stage = by_name.get(alloc.stage.lower())
        if stage is None:
            pass  # 阶段对不上：下面的 unmatched 警告已经说明
        elif stage.allocation_amount is None and stage.allocation_total is None:
            stage.allocation_amount = alloc.amount
            stage.allocation_total = alloc.total
            stage.allocation_basis = alloc.basis
            applied = True
        elif (stage.allocation_amount, stage.allocation_total) != (
            alloc.amount,
            alloc.total,
        ):
            warnings.append(
                f"The file allocates '{stage.name}' by {alloc.amount:g} of"
                f" {alloc.total:g} {alloc.basis}, but the goal and scope already uses"
                f" {stage.allocation_amount:g} of {stage.allocation_total:g}; kept the"
                " goal and scope."
            )
    if unrecognised:
        listed = ", ".join(f"'{u}' ({n})" for u, n in sorted(unrecognised.items()))
        warnings.append(
            f"Units not recognised, kept as written without a standard unit: {listed}."
        )
    if unmatched:
        warnings.append(
            "Stages in the file but not in the goal and scope: "
            + ", ".join(unmatched)
            + ". Their activities were imported without a stage."
        )
    return ImportSummary(
        source_file_id=source.id,
        sheet=extraction.sheet,
        layout=extraction.layout,
        activities=len(extraction.flows),
        links=len(extraction.links),
        stages=list(extraction.stages),
        stages_adopted=adopted,
        replaced=replaced,
        unmatched_stages=unmatched,
        reference_flow=reference,
        allocation=allocation,
        allocation_applied=applied,
        empty_rows=len(extraction.empty_rows),
        warnings=warnings,
    )


def _flag_issues(
    session: Session, extraction: MatrixExtraction, activities: list[Activity]
) -> None:
    """读文件时发现的数据问题（FR-16）挂到对应的活动上：同一行读出来的活动（矩阵一行在几个阶段
    各是一条）都挂；Word 报告的问题带过程名，只挂那个过程的。存进 quality_flag，研究员修好或确认后消失。"""
    by_row: dict[int, list[Activity]] = {}
    for a in activities:
        if a.source_row is not None:
            by_row.setdefault(a.source_row, []).append(a)
    seen: set[tuple[int, str]] = set()
    for issue in extraction.issues:
        for a in by_row.get(issue.source_row, []):
            if issue.process is not None and a.process != issue.process:
                continue
            if (a.id, issue.type) in seen:
                continue  # 同一条活动同一类问题只记一次（矩阵一行可能在几个阶段都写反）
            seen.add((a.id, issue.type))
            session.add(
                QualityFlag(activity_id=a.id, type=issue.type, message=issue.message)
            )


def relink_unassigned(session: Session, dp: Datapoint) -> None:
    """Goal & Scope 加回（或改名对上）一个阶段后，把之前对不上、没有阶段的活动和过程挂回去。

    活动按文件里写的阶段名对应（不分大小写）；过程跟着它的活动走（矩阵版式里过程名 = 阶段名）。
    """
    by_name = {s.name.lower(): s.id for s in dp.stages}
    loose = select(Activity).where(
        Activity.datapoint_id == dp.id,
        Activity.stage_id.is_(None),
        Activity.stage.is_not(None),
    )
    for activity in session.scalars(loose):
        activity.stage_id = by_name.get(activity.stage.lower())
    session.flush()
    for process in session.scalars(
        select(Process).where(Process.datapoint_id == dp.id, Process.stage_id.is_(None))
    ):
        process.stage_id = session.scalar(
            select(Activity.stage_id)
            .where(Activity.process_id == process.id, Activity.stage_id.is_not(None))
            .limit(1)
        ) or by_name.get(process.name.lower())
    session.flush()
