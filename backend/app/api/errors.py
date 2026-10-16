"""统一的错误响应 {code, message}（Detailed Design 第 6 节的约定）。"""

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


def api_error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"code": code, "message": message})


def _field_label(loc: tuple) -> str:
    # loc 像 ("body", "stages", 1)：去掉 "body"，拼成 stages[1]
    parts = [str(p) for p in loc if p not in ("body", "query", "path")]
    label = ""
    for p in parts:
        label += f"[{p}]" if p.isdigit() else (f".{p}" if label else p)
    return label


async def validation_error_handler(_request: Request, exc: RequestValidationError):
    """FastAPI 自动检查请求格式（类型、必填）失败时，也按 {code, message} 返回。

    message 取第一条错误，给页面直接显示；errors 是全部错误，给前端标到对应输入框。
    """
    errors = [
        {"field": _field_label(tuple(e["loc"])), "message": e["msg"]}
        for e in exc.errors()
    ]
    first = errors[0]
    message = (
        f"{first['field']}: {first['message']}" if first["field"] else first["message"]
    )
    return JSONResponse(
        status_code=422,
        content={"code": "invalid_input", "message": message, "errors": errors},
    )
