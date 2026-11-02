"""纠错记忆的查看和删除（S2，FR-18）。

GET    /api/v1/correction-memory        全部记忆，最近改的排前面
DELETE /api/v1/correction-memory/{id}   删一条记错的（写审计日志；审核人不能删）

记忆在审核时自动写入（app/api/mappings.py 的 _decide → app/agent/memory.remember），这里没有新建接口。
"""

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy import select

from app.api.errors import api_error
from app.api.mappings import FactorOut, factor_out
from app.api.types import UtcDatetime
from app.audit import record
from app.auth import require_editor
from app.db import SessionDep
from app.models import CorrectionMemory

router = APIRouter(prefix="/api/v1", tags=["correction memory"])


class MemoryOut(BaseModel):
    id: int
    activity_name: str
    unit: str
    factor: FactorOut
    times_used: int
    updated_at: UtcDatetime
    updated_by: str


def memory_out(m: CorrectionMemory) -> MemoryOut:
    return MemoryOut(
        id=m.id,
        activity_name=m.activity_name or m.activity_name_norm,
        unit=m.unit,
        factor=factor_out(m.factor),
        times_used=m.times_used,
        updated_at=m.updated_at,
        updated_by=m.updated_by,
    )


@router.get("/correction-memory", response_model=list[MemoryOut])
def list_memory(session: SessionDep):
    rows = session.scalars(
        select(CorrectionMemory).order_by(
            CorrectionMemory.updated_at.desc(), CorrectionMemory.id.desc()
        )
    )
    return [memory_out(m) for m in rows]


@router.delete(
    "/correction-memory/{memory_id}",
    status_code=204,
    dependencies=[Depends(require_editor)],
)
def delete_memory(memory_id: int, session: SessionDep):
    m = session.get(CorrectionMemory, memory_id)
    if m is None:
        return api_error(
            404, "memory_not_found", f"Correction memory {memory_id} not found."
        )
    before = memory_out(m).model_dump(mode="json")
    record(session, "correction_memory", m.id, "delete", before, None)
    session.delete(m)
    session.commit()
    return Response(status_code=204)
