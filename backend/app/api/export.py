"""导出接口（M5，#12）：GET /api/v1/datapoints/{id}/export?format=xlsx|json&allow_open=false

- 还有没审核的行：409 `unreviewed_rows`，带条数（页面据此问研究员“仍要导出吗？”）；
  allow_open=true 时照样导出，那些行标 “NOT REVIEWED”（FR-14）
- Goal & Scope 不完整：409 `goal_scope_incomplete`
内容见 app/export.py。
"""

import re
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response

from app.api.errors import api_error
from app.db import SessionDep
from app.export import build_export, to_xlsx, unreviewed_count
from app.lcia import GoalScopeIncomplete
from app.models import Datapoint

router = APIRouter(prefix="/api/v1", tags=["export"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _filename(dp: Datapoint, ext: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", dp.name).strip("_") or "datapoint"
    return f"{safe}_lca_export.{ext}"


@router.get("/datapoints/{datapoint_id}/export")
def export_datapoint(
    datapoint_id: int,
    session: SessionDep,
    format: Literal["xlsx", "json"] = "xlsx",
    allow_open: bool = False,
):
    dp = session.get(Datapoint, datapoint_id)
    if dp is None:
        return api_error(
            404, "datapoint_not_found", f"Datapoint {datapoint_id} not found."
        )
    try:
        open_rows = unreviewed_count(session, dp)
        if open_rows and not allow_open:
            return JSONResponse(
                status_code=409,
                content={
                    "code": "unreviewed_rows",
                    "message": f"{open_rows} flows are not reviewed yet. They will be"
                    " flagged as NOT REVIEWED in the file.",
                    "unreviewed": open_rows,
                },
            )
        data = build_export(session, dp)
    except GoalScopeIncomplete:
        return api_error(
            409,
            "goal_scope_incomplete",
            "Set the functional unit, reference amount and impact categories"
            " in Goal & Scope first.",
        )
    disposition = f'attachment; filename="{_filename(dp, format)}"'
    if format == "json":
        return JSONResponse(data, headers={"Content-Disposition": disposition})
    return Response(
        to_xlsx(data), media_type=XLSX, headers={"Content-Disposition": disposition}
    )
