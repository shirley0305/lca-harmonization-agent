"""清单接口（#7 第二部分、#10）：上传活动文件（三种版式）并导入到 datapoint、读取活动清单。

POST /api/v1/datapoints/{id}/files：文件 → 抽取（matrix_extract）→ 存进数据库（inventory_import）。
任何一步出错，整次导入一起撤销（不会留下半截数据）。
同名文件再次导入 = 替换上一次的导入（已审核过的不让替换，返回 409）。
GET /api/v1/datapoints/{id}/files：导入过哪些文件；DELETE …/files/{file_id}：删掉一次导入（规则同上）。
"""

import json
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Form, UploadFile
from pydantic import BaseModel
from sqlalchemy import select

from app.api import files
from app.api.errors import api_error
from app.api.types import GhgScopeOut, ghg_out
from app.audit import record
from app.auth import require_editor
from app.column_mapping import extract_mapped
from app.db import SessionDep
from app.derivation import add_derivation
from app.file_preview import FilePreviewError, read_rows
from app.ghg_scope import CODES, ghg_scope, label
from app.inventory_import import (
    ImportConflictError,
    ImportSummary,
    delete_import,
    import_matrix,
    list_imports,
)
from app.matrix_extract import CALCULATION_SHEET, MatrixExtractError, extract_matrix
from app.models import Activity, Datapoint, SourceFile
from app.report_extract import extract_report
from app.units import standardize

router = APIRouter(prefix="/api/v1", tags=["inventory"])


class ImportResult(BaseModel):
    source_file_id: int
    sheet: str
    # iso_matrix（矩阵）/ activity_list（活动清单）/ calculation_sheet（计算表）/ mapped_table（按列映射）
    layout: str
    activities: int
    links: int
    stages: list[str]
    stages_adopted: bool
    replaced: bool  # 替换了同名文件的上一次导入
    unmatched_stages: list[str]
    reference_flow: dict | None
    # 文件给的分摊 {stage, amount, total, basis}；allocation_applied = 已存到 Goal & Scope 的阶段上
    allocation: dict | None = None
    allocation_applied: bool = False
    empty_rows: int
    warnings: list[str]


class ImportedFile(BaseModel):
    id: int
    filename: str
    layout: (
        str | None
    )  # iso_matrix / activity_list / calculation_sheet / mapped_table / report_tables
    sheet: str | None
    uploaded_at: datetime
    activities: int


class DeletedImport(BaseModel):
    source_file_id: int
    activities_deleted: int


class ActivityOut(BaseModel):
    id: int
    source_file_id: int | None
    source_row: int | None
    name: str
    quantity: float | None
    unit: str | None
    std_quantity: float | None  # 标准化后的数量和单位（单位认不出时为空）
    std_unit: str | None
    flow_type: str | None
    category: (
        str | None
    )  # Agent 分的类（或研究员改的），如 "Electricity (Office)"；还没分为空
    stage: str | None  # 文件里写的阶段
    stage_id: int | None  # 对应的 Goal & Scope 阶段（对应不上为空）
    process_id: int | None
    ghg_scope: GhgScopeOut | None = None  # FR-35：还没分类时为空


def not_found(datapoint_id: int):
    return api_error(404, "datapoint_not_found", f"Datapoint {datapoint_id} not found.")


@router.post(
    "/datapoints/{datapoint_id}/files",
    response_model=ImportResult,
    status_code=201,
    dependencies=[Depends(require_editor)],
)
def upload_and_import(
    datapoint_id: int,
    file: UploadFile,
    session: SessionDep,
    sheet: str | None = None,
    mapping: Annotated[str | None, Form()] = None,
):
    """上传一个活动文件，把活动、阶段、过程链存进这个 datapoint。

    不带 mapping：专家的三种版式自动识别（ISO 技术矩阵、活动清单、计算表），收 .xlsx；
    LCA 报告（.docx，S3）读报告里所有的清单表（app/report_extract.py）。
    带 mapping（JSON：{"header_row": Excel 行号, "columns": {"列号": "含义"}}，研究员在页面上确认过的
    列映射，#7 ①）：按映射一行一条活动读，.xlsx 和 .csv 都行。
    sheet：研究员在预览里选着的工作表；不是活动表时自动找。
    """
    dp = session.get(Datapoint, datapoint_id)
    if dp is None:
        return not_found(datapoint_id)

    data = file.file.read(files.MAX_UPLOAD_BYTES + 1)
    if len(data) > files.MAX_UPLOAD_BYTES:
        limit_mb = files.MAX_UPLOAD_BYTES // (1024 * 1024)
        return api_error(
            413, "file_too_large", f"The file is larger than {limit_mb} MB."
        )
    filename = file.filename or "upload.xlsx"
    try:
        if mapping is not None:
            extraction = _extract_with_mapping(data, filename, sheet, mapping)
        elif filename.lower().endswith(".docx"):
            extraction = extract_report(data)
        elif not filename.lower().endswith(".xlsx"):
            return api_error(
                422,
                "needs_mapping",
                "This file is not one of the known layouts: confirm its columns first.",
            )
        else:
            extraction = extract_matrix(data, sheet=sheet)
            if extraction.layout == CALCULATION_SHEET:
                add_derivation(extraction, data)
    except (MatrixExtractError, FilePreviewError) as e:
        return api_error(422, e.code, e.message)

    try:
        summary: ImportSummary = import_matrix(session, dp, filename, extraction)
        session.commit()
    except ImportConflictError as e:
        session.rollback()
        return api_error(409, e.code, e.message)
    except Exception:
        session.rollback()  # 存到一半出错：全部撤销
        raise
    return ImportResult(**summary.__dict__)


def _extract_with_mapping(data: bytes, filename: str, sheet: str | None, mapping: str):
    """研究员确认的列映射 → 按映射读整张表。格式不对 → 422 bad_mapping。"""
    try:
        body = json.loads(mapping)
        header_row = int(body["header_row"])
        columns = {int(k): str(v) for k, v in dict(body["columns"]).items()}
    except (ValueError, KeyError, TypeError) as e:
        raise MatrixExtractError(
            "bad_mapping",
            'mapping must be JSON like {"header_row": 3, "columns": {"0": "name"}}.',
        ) from e
    chosen, rows = read_rows(data, filename, sheet)
    return extract_mapped(rows, header_row, columns, chosen)


@router.get("/datapoints/{datapoint_id}/files", response_model=list[ImportedFile])
def list_imported_files(datapoint_id: int, session: SessionDep):
    """这个 datapoint 导入过的文件，按导入顺序，每个带活动条数。"""
    dp = session.get(Datapoint, datapoint_id)
    if dp is None:
        return not_found(datapoint_id)
    return [
        ImportedFile(
            id=f.id,
            filename=f.filename,
            layout=(f.profile or {}).get("layout"),
            sheet=(f.profile or {}).get("sheet"),
            # SQLite 存时间会丢掉时区标记，读出来是“不带时区”的 UTC 时间；补回 UTC，
            # 浏览器才会换算成本地时间（否则新加坡显示会早 8 小时）
            uploaded_at=f.uploaded_at
            if f.uploaded_at.tzinfo
            else f.uploaded_at.replace(tzinfo=UTC),
            activities=n,
        )
        for f, n in list_imports(session, dp)
    ]


@router.delete(
    "/datapoints/{datapoint_id}/files/{file_id}",
    response_model=DeletedImport,
    dependencies=[Depends(require_editor)],
)
def delete_imported_file(datapoint_id: int, file_id: int, session: SessionDep):
    """删掉一次导入：这个文件带进来的活动、过程链和没人用的过程。已审核过的拒绝（409）。"""
    dp = session.get(Datapoint, datapoint_id)
    if dp is None:
        return not_found(datapoint_id)
    source = session.get(SourceFile, file_id)
    if (
        source is None or source.datapoint_id != datapoint_id
    ):  # 不属于这个 datapoint 也当作找不到
        return api_error(
            404,
            "file_not_found",
            f"File {file_id} was not imported into this datapoint.",
        )
    try:
        deleted = delete_import(session, dp, source)
        session.commit()
    except ImportConflictError as e:
        session.rollback()
        return api_error(409, e.code, e.message)
    except Exception:
        session.rollback()
        raise
    return DeletedImport(source_file_id=file_id, activities_deleted=deleted)


@router.get("/datapoints/{datapoint_id}/activities", response_model=list[ActivityOut])
def list_activities(datapoint_id: int, session: SessionDep):
    """这个 datapoint 的活动清单，按文件和行号排序。"""
    if session.get(Datapoint, datapoint_id) is None:
        return not_found(datapoint_id)
    rows = session.scalars(
        select(Activity)
        .where(Activity.datapoint_id == datapoint_id)
        .order_by(Activity.source_file_id, Activity.source_row, Activity.id)
    )
    return [_activity_out(a) for a in rows]


def _activity_out(a: Activity) -> ActivityOut:
    std_quantity, std_unit = a.std_quantity, a.std_unit
    if std_unit is None:  # 单位标准化之前导入的记录：当场按原单位算一次
        std_quantity, std_unit = standardize(a.quantity, a.unit)
    return ActivityOut(
        id=a.id,
        source_file_id=a.source_file_id,
        source_row=a.source_row,
        name=a.raw_name,
        quantity=a.quantity,
        unit=a.unit,
        std_quantity=std_quantity,
        std_unit=std_unit,
        flow_type=a.flow_type,
        category=a.category,
        stage=a.stage,
        stage_id=a.stage_id,
        process_id=a.process_id,
        ghg_scope=ghg_out(
            ghg_scope(a.raw_name, a.category, std_unit or a.unit, a.ghg_scope)
        ),
    )


# ---- GHG scope（FR-35）：规则建议，研究员可以改 ----


class GhgOption(BaseModel):
    code: str
    label: str


@router.get("/ghg-scopes", response_model=list[GhgOption])
def list_ghg_scopes():
    """下拉框的选项：Scope 1、Scope 2、Scope 3 的 15 个类别。"""
    return [GhgOption(code=c, label=label(c)) for c in CODES]


class GhgScopeIn(BaseModel):
    code: str | None  # None = 回到规则建议


@router.put(
    "/activities/{activity_id}/ghg-scope",
    response_model=ActivityOut,
    dependencies=[Depends(require_editor)],
)
def set_ghg_scope(activity_id: int, body: GhgScopeIn, session: SessionDep):
    """研究员改一条活动的 GHG scope（写审计日志）；null = 回到规则建议。"""
    a = session.get(Activity, activity_id)
    if a is None:
        return api_error(
            404, "activity_not_found", f"Activity {activity_id} not found."
        )
    if body.code is not None and body.code not in CODES:
        return api_error(422, "unknown_ghg_scope", f"'{body.code}' is not a GHG scope.")
    if a.ghg_scope != body.code:
        record(
            session,
            "activity",
            a.id,
            "set_ghg_scope",
            {"ghg_scope": a.ghg_scope},
            {"ghg_scope": body.code},
        )
        a.ghg_scope = body.code
    session.commit()
    session.refresh(a)
    return _activity_out(a)
