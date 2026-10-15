"""上传文件预览接口（#6，FR-02）。

这里只负责“收发”：从请求里拿到文件 → 交给 file_preview.preview_file → 把结果或错误变成 HTTP 响应。
真正读文件的逻辑在 app/file_preview.py（类比 Spring：这里是 Controller，那边是 Service）。

这一版不保存文件、不进数据库：只给研究员看一眼“系统读到了什么”。
保存到某个 datapoint（POST /datapoints/{id}/files）等 datapoint 接口做好后再加。
"""

from fastapi import APIRouter, UploadFile
from fastapi.responses import JSONResponse

from app.file_preview import FilePreview, FilePreviewError, preview_file

router = APIRouter(prefix="/api/v1/files", tags=["files"])

# 导师的 Matrix 每个约 33 MB，留一些余量
MAX_UPLOAD_BYTES = 50 * 1024 * 1024


def api_error(status: int, code: str, message: str) -> JSONResponse:
    """统一的错误格式 {code, message}（Detailed Design 第 6 节的约定）。"""
    return JSONResponse(status_code=status, content={"code": code, "message": message})


@router.post("/preview", response_model=FilePreview)
def preview_upload(file: UploadFile, sheet: str | None = None):
    """上传一个 .xlsx / .csv，返回前 50 行的原样预览。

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
