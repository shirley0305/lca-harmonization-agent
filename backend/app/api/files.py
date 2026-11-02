"""上传文件预览接口（#6，FR-02）。

这里只负责“收发”：从请求里拿到文件 → 交给 file_preview.preview_file → 把结果或错误变成 HTTP 响应。
真正读文件的逻辑在 app/file_preview.py（类比 Spring：这里是 Controller，那边是 Service）。

这一版不保存文件、不进数据库：只给研究员看一眼“系统读到了什么”。
保存到某个 datapoint（POST /datapoints/{id}/files）等 datapoint 接口做好后再加。
"""

from fastapi import APIRouter, Depends, UploadFile
from pydantic import BaseModel

from app.agent.llm import LLMError
from app.api.errors import api_error
from app.api.runs import LLMFactoryDep
from app.auth import require_editor
from app.column_mapping import ROLE_LABELS, guess_columns
from app.file_preview import FilePreview, FilePreviewError, preview_file, read_rows
from app.matrix_extract import MatrixExtractError, extract_matrix
from app.report_extract import extract_report

router = APIRouter(prefix="/api/v1/files", tags=["files"])

# 导师的 Matrix 每个约 33 MB，留一些余量
MAX_UPLOAD_BYTES = 50 * 1024 * 1024


@router.post(
    "/preview", response_model=FilePreview, dependencies=[Depends(require_editor)]
)
def preview_upload(file: UploadFile, sheet: str | None = None):
    """上传一个 .xlsx / .csv / .docx，返回前 50 行的原样预览（Word 报告的每张表当一张工作表）。

    `sheet` 可选：要看的工作表名（不填 = 第一张）。

    注意这里用的是普通 def 而不是 async def：读 Excel 是“埋头计算”的活，
    FastAPI 会把普通 def 放到后台线程里跑，不会卡住其他请求。
    """
    # 多读 1 个字节：读满说明文件超过上限
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        limit_mb = MAX_UPLOAD_BYTES // (1024 * 1024)
        return api_error(
            413, "file_too_large", f"The file is larger than {limit_mb} MB."
        )
    try:
        return preview_file(data, file.filename or "", sheet=sheet)
    except FilePreviewError as e:
        return api_error(422, e.code, e.message)


class ColumnOut(BaseModel):
    index: int  # 0 起算的列号
    label: str
    role: str  # name / quantity / unit / stage / process / flow_type / ignore
    confidence: float
    source: str  # rule / content / llm / none
    needs_review: bool


class ColumnGuessOut(BaseModel):
    sheet: str
    # 专家三种固定版式之一（iso_matrix / activity_list / calculation_sheet）→ 不用映射，直接导入；
    # 为空 → 要按列映射导入，看 columns
    layout: str | None
    header_row: int | None = None  # Excel 行号
    columns: list[ColumnOut] = []
    roles: dict[str, str] = ROLE_LABELS  # 含义 → 说明（页面下拉框用）
    warnings: list[str] = []


def _read_upload(file: UploadFile):
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        limit_mb = MAX_UPLOAD_BYTES // (1024 * 1024)
        return None, api_error(
            413, "file_too_large", f"The file is larger than {limit_mb} MB."
        )
    return data, None


@router.post(
    "/columns", response_model=ColumnGuessOut, dependencies=[Depends(require_editor)]
)
def guess_upload_columns(
    file: UploadFile,
    llm_factory: LLMFactoryDep,
    sheet: str | None = None,
    header_row: int | None = None,
):
    """猜一张表的表头行和每列的含义（#7 ①，FR-03）。不保存任何东西。

    专家的三种版式能自动识别时只返回 layout；否则返回猜测的列映射，由研究员在页面上确认。
    header_row（Excel 行号）可选：研究员改了表头行时带上，按它重新猜。
    规则认不出的列问 LLM，只发列标题；没配置 LLM 时只用规则，认不出的留给研究员。
    """
    data, error = _read_upload(file)
    if error:
        return error
    filename = file.filename or ""
    if filename.lower().endswith(".xlsx") and header_row is None:
        try:
            m = extract_matrix(data, sheet=sheet)
            return ColumnGuessOut(sheet=m.sheet, layout=m.layout)
        except MatrixExtractError as e:
            if e.code in ("choose_sheet", "unreadable_file", "sheet_not_found"):
                return api_error(422, e.code, e.message)
            # 不是专家版式：往下按列映射猜
    if filename.lower().endswith(".docx") and header_row is None:
        # LCA 报告（S3）：有清单表就整份按清单表导入；没有就按列映射读选着的那张表
        try:
            m = extract_report(data)
            return ColumnGuessOut(sheet=m.sheet, layout=m.layout, warnings=m.warnings)
        except MatrixExtractError as e:
            if e.code != "no_inventory_tables":
                return api_error(422, e.code, e.message)
    try:
        chosen, rows = read_rows(data, filename, sheet)
    except FilePreviewError as e:
        return api_error(422, e.code, e.message)
    warnings = []
    try:
        llm = llm_factory()
    except LLMError:
        llm = None
        warnings.append(
            "AI suggestions are off (no LLM configured): unrecognised columns are left "
            "for you to set."
        )
    guess = guess_columns(rows, header_row - 1 if header_row else None, llm=llm)
    return ColumnGuessOut(
        sheet=chosen,
        layout=None,
        header_row=guess.header_row,
        columns=[ColumnOut(**c.__dict__) for c in guess.columns],
        warnings=warnings + guess.warnings,
    )
