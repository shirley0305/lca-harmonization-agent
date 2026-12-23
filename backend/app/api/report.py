"""报告草稿的接口（12/21，11 的 ⑤）：页面在 Results 页右侧抽屉里用。

开始 → 后台 planner 出大纲 → 停下等研究员（interrupt）→ 研究员确认大纲 → 后台 writer 并行写、checker 核对
→ 完成，可以单节重写、导出 Word。页面每隔一会儿 GET 一次看进度。状态都在 LangGraph checkpoint 里
（见 app/agent/checkpoint.py），不另建表；后端重启后可以“继续”。
"""

import logging
import re
import threading
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Body, Depends
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent import report
from app.agent.ask import load_results
from app.agent.checkpoint import checkpointer
from app.agent.llm import LLMClient, LLMError
from app.agent.tracing import traced
from app.api.errors import api_error
from app.api.runs import LLMFactoryDep, SessionFactoryDep
from app.audit import record
from app.auth import require_editor
from app.db import SessionDep
from app.models import Activity, Datapoint
from app.rate_limit import rate_limit
from app.report_export import to_docx

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["report"])

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def get_checkpointer():
    return checkpointer()


CheckpointerDep = Annotated[object, Depends(get_checkpointer)]
EDITOR = [Depends(require_editor)]

# 正在后台跑的报告（datapoint id）和上一次失败的原因：只在这个进程里
_running: set[int] = set()
_errors: dict[int, str] = {}
_lock = threading.Lock()


def _is_running(dp_id: int) -> bool:
    with _lock:
        return dp_id in _running


def _graph(llm: LLMClient | None, session_factory, saver):
    return report.build_graph(llm, session_factory, saver)  # type: ignore[arg-type]


def _in_background(dp_id: int, work: Callable[[], None], llm=None) -> None:
    """后台跑一段图；出错记原因（页面显示），checkpoint 留着，可以“继续”或丢弃重来。"""
    try:
        work()
        with _lock:
            _errors.pop(dp_id, None)
    except Exception as e:  # 后台任务：任何错误都要记下来给页面看，不能悄悄丢掉
        log.exception("Report draft for datapoint %s failed", dp_id)
        with _lock:
            _errors[dp_id] = str(e) or e.__class__.__name__
    finally:
        with _lock:
            _running.discard(dp_id)
        if llm is not None and hasattr(llm, "save"):
            llm.save()  # 追踪记录（llm_call）结束时一起写


def _claim(dp_id: int) -> bool:
    with _lock:
        if dp_id in _running:
            return False
        _running.add(dp_id)
        _errors.pop(dp_id, None)
        return True


class SectionIn(BaseModel):
    title: str = Field(max_length=200)
    brief: str = Field(default="", max_length=1000)
    sources: list[str] = Field(default_factory=list, max_length=20)


class RedraftIn(BaseModel):
    # 研究员给 writer 的一句要求（可选，12/23）：如“写短一点”“先讲电力”
    instruction: str = Field("", max_length=300)


class OutlineIn(BaseModel):
    sections: list[SectionIn] = Field(max_length=50)


def _state(dp_id: int, saver) -> dict:
    g = _graph(None, None, saver)
    out = report.snapshot(g, dp_id, _is_running(dp_id))
    with _lock:
        out["error"] = _errors.get(dp_id)
    out["sources"] = [
        {"name": n, "description": report.TOOLS[n].description} for n in report.SOURCES
    ]
    return out


def _datapoint(session: Session, dp_id: int):
    dp = session.get(Datapoint, dp_id)
    if dp is None:
        return None, api_error(
            404, "datapoint_not_found", f"Datapoint {dp_id} not found."
        )
    return dp, None


def _llm(llm_factory, session: Session, dp_id: int):
    try:
        return traced(llm_factory(), session, dp_id, None, "cradle.report"), None
    except LLMError as e:
        return None, api_error(503, "llm_not_configured", str(e))


@router.get("/datapoints/{datapoint_id}/report")
def get_report(datapoint_id: int, session: SessionDep, saver: CheckpointerDep):
    _, err = _datapoint(session, datapoint_id)
    return err or _state(datapoint_id, saver)


@router.post(
    "/datapoints/{datapoint_id}/report",
    status_code=202,
    dependencies=[*EDITOR, rate_limit("agent")],
)
def start_report(
    datapoint_id: int,
    session: SessionDep,
    background: BackgroundTasks,
    session_factory: SessionFactoryDep,
    llm_factory: LLMFactoryDep,
    saver: CheckpointerDep,
):
    """开始起草：要有活动和结果；已经有一份（没丢弃）时不重开。"""
    dp, err = _datapoint(session, datapoint_id)
    if err:
        return err
    n = session.scalar(
        select(func.count())
        .select_from(Activity)
        .where(Activity.datapoint_id == datapoint_id)
    )
    if not n:
        return api_error(
            422, "no_activities", "Import activities before drafting a report."
        )
    result, reason = load_results(session, dp)
    if result is None:
        return api_error(422, "no_results", f"No results to report yet: {reason}")
    if _state(datapoint_id, saver)["status"] != "none":
        return api_error(
            409,
            "report_exists",
            "This study already has a report draft. Discard it to start again.",
        )
    llm, err = _llm(llm_factory, session, datapoint_id)
    if err:
        return err
    if not _claim(datapoint_id):
        return api_error(409, "report_running", "The report is already being drafted.")
    g = _graph(llm, session_factory, saver)
    background.add_task(
        _in_background, datapoint_id, lambda: report.start(g, datapoint_id), llm
    )
    return _state(datapoint_id, saver)


@router.put(
    "/datapoints/{datapoint_id}/report/outline",
    status_code=202,
    dependencies=EDITOR,
)
def approve_outline(
    datapoint_id: int,
    body: OutlineIn,
    session: SessionDep,
    background: BackgroundTasks,
    session_factory: SessionFactoryDep,
    llm_factory: LLMFactoryDep,
    saver: CheckpointerDep,
):
    """研究员确认（可能改过）的大纲：图从 interrupt 处接着跑，writer 开始写。"""
    _, err = _datapoint(session, datapoint_id)
    if err:
        return err
    if _state(datapoint_id, saver)["status"] != "review":
        return api_error(
            409, "not_waiting", "The report is not waiting for an outline."
        )
    try:
        outline = report.clean_outline([s.model_dump() for s in body.sections])
    except ValueError as e:
        return api_error(422, "invalid_outline", str(e))
    llm, err = _llm(llm_factory, session, datapoint_id)
    if err:
        return err
    if not _claim(datapoint_id):
        return api_error(409, "report_running", "The report is already being drafted.")
    record(
        session,
        "report",
        datapoint_id,
        "approve_outline",
        None,
        {"sections": [s["title"] for s in outline]},
    )
    session.commit()
    g = _graph(llm, session_factory, saver)
    background.add_task(
        _in_background,
        datapoint_id,
        lambda: report.approve(g, datapoint_id, outline),
        llm,
    )
    return _state(datapoint_id, saver)


@router.post(
    "/datapoints/{datapoint_id}/report/sections/{index}/redraft",
    status_code=202,
    dependencies=[*EDITOR, rate_limit("agent")],
)
def redraft_section(
    datapoint_id: int,
    index: int,
    session: SessionDep,
    background: BackgroundTasks,
    session_factory: SessionFactoryDep,
    llm_factory: LLMFactoryDep,
    saver: CheckpointerDep,
    body: Annotated[RedraftIn | None, Body()] = None,
):
    _, err = _datapoint(session, datapoint_id)
    if err:
        return err
    st = _state(datapoint_id, saver)
    if st["status"] != "done":
        return api_error(
            409, "not_done", "Sections can be redrafted once the draft is finished."
        )
    request = (body.instruction if body else "").strip() or None
    if not 0 <= index < len(st["outline"]):
        return api_error(404, "section_not_found", f"No section {index}.")
    llm, err = _llm(llm_factory, session, datapoint_id)
    if err:
        return err
    if not _claim(datapoint_id):
        return api_error(409, "report_running", "The report is already being drafted.")
    if request:
        record(
            session,
            "report",
            datapoint_id,
            "redraft_section",
            None,
            {"section": st["outline"][index]["title"], "request": request},
        )
        session.commit()
    g = _graph(llm, session_factory, saver)
    background.add_task(
        _in_background,
        datapoint_id,
        lambda: report.redraft(g, llm, datapoint_id, index, request),
        llm,
    )
    return _state(datapoint_id, saver)


@router.post(
    "/datapoints/{datapoint_id}/report/continue",
    status_code=202,
    dependencies=EDITOR,
)
def continue_report(
    datapoint_id: int,
    session: SessionDep,
    background: BackgroundTasks,
    session_factory: SessionFactoryDep,
    llm_factory: LLMFactoryDep,
    saver: CheckpointerDep,
):
    """后端在半路停了（重启、出错）：从最后一个 checkpoint 接着跑，已经写好的不重写。"""
    _, err = _datapoint(session, datapoint_id)
    if err:
        return err
    if _state(datapoint_id, saver)["status"] != "stopped":
        return api_error(409, "not_stopped", "There is nothing to continue.")
    llm, err = _llm(llm_factory, session, datapoint_id)
    if err:
        return err
    if not _claim(datapoint_id):
        return api_error(409, "report_running", "The report is already being drafted.")
    g = _graph(llm, session_factory, saver)
    background.add_task(
        _in_background, datapoint_id, lambda: report.resume(g, datapoint_id), llm
    )
    return _state(datapoint_id, saver)


@router.delete("/datapoints/{datapoint_id}/report", dependencies=EDITOR)
def discard_report(datapoint_id: int, session: SessionDep, saver: CheckpointerDep):
    _, err = _datapoint(session, datapoint_id)
    if err:
        return err
    if _is_running(datapoint_id):
        return api_error(
            409, "report_running", "Wait until the agents finish, then discard."
        )
    saver.delete_thread(report.thread_id(datapoint_id))  # type: ignore[attr-defined]
    record(session, "report", datapoint_id, "discard", None, None)
    session.commit()
    with _lock:
        _errors.pop(datapoint_id, None)
    return _state(datapoint_id, saver)


@router.get("/datapoints/{datapoint_id}/report/export")
def export_report(datapoint_id: int, session: SessionDep, saver: CheckpointerDep):
    dp, err = _datapoint(session, datapoint_id)
    if err:
        return err
    st = _state(datapoint_id, saver)
    if st["status"] != "done":
        return api_error(
            409, "not_done", "The report can be exported once the draft is finished."
        )
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", dp.name).strip("_") or "datapoint"
    return Response(
        to_docx(dp, st["sections"], st.get("summary")),
        media_type=DOCX,
        headers={
            "Content-Disposition": f'attachment; filename="{safe}_lca_report.docx"'
        },
    )
