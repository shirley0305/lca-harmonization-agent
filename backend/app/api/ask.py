"""研究问答接口（C1，FR-22）：POST /api/v1/datapoints/{id}/ask  {"question": "...", "page": "inventory"}

page = 研究员在哪一页提问（overview / goal_scope / inventory / review / results，可不填）。
还没有结果（Goal & Scope 没填完、没有接受过的因子）也能问：用到结果的工具会告诉 LLM 原因。

Agent 见 app/agent/ask.py（planner + tools：LLM 选工具，工具是确定性代码，数字只来自工具）。
回答：一段文字、它依据的活动（只留工具结果里出现过的）、查了哪些工具（页面上可以展开看）、用了多少 token。
同步返回（真实 LLM 一般 5–20 秒）；审核人也能问（只读）。每次提问记审计日志（问题和依据的活动，不记回答全文）。

12/11 加：
- history：前几轮的问题和回答（页面记着、每次带上；服务器不存对话），可以追问
- POST …/ask/stream：同样的问答，用 SSE（Server-Sent Events）边算边推给页面——
  event: step（开始查哪个工具）/ text（回答的一小段文字）/ reset（清掉刚才的文字）/ done（完整结果，同 /ask）/ error
  为什么用 SSE 而不是 WebSocket：只需要服务器单向往页面推，SSE 就是普通 HTTP 响应，代理、鉴权都不用另配
"""

import json
import logging
import queue
import threading
from collections.abc import Iterator

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent import actions
from app.agent.ask import MAX_QUESTION, ask, load_results
from app.agent.llm import LLMError
from app.agent.tracing import traced
from app.api import ask_conversations as conversations
from app.api.errors import api_error
from app.api.runs import LLMFactoryDep
from app.api.types import UtcDatetime
from app.audit import record
from app.db import SessionDep
from app.models import Activity, Datapoint, ImpactCategory
from app.rate_limit import rate_limit

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["ask"])


class HistoryTurn(BaseModel):
    question: str = Field(max_length=MAX_QUESTION)
    answer: str = Field(max_length=4000)


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION)
    page: str | None = Field(default=None, max_length=30)
    history: list[HistoryTurn] = Field(default_factory=list, max_length=20)
    # 12/25：接着服务器上的这个对话问（历史从服务器取，不用 history）；不带 = 开一个新对话
    conversation_id: int | None = None


class CitedActivity(BaseModel):
    activity_id: int
    name: str  # 原名（页面显示用；发给 LLM 的是脱敏名）
    stage: str | None


class StepOut(BaseModel):
    tool: str
    args: dict
    error: str | None = None


class ChartRow(BaseModel):
    label: str
    activity_id: int | None = None
    value: float  # 占比（0–1）或总量的变化（0.082 = +8.2%）
    text: str  # 显示的数，如 “93.1%”、“+8.2%”


class Chart(BaseModel):
    title: str
    kind: str  # share（占比）/ change（换因子后总量的变化，有正有负）
    rows: list[ChartRow]


class ProposalRowOut(BaseModel):
    mapping_id: int
    activity_id: int
    activity: str
    stage: str | None
    factor: str
    unit: str
    confidence: float | None


class ProposalOut(BaseModel):
    """12/18 Agent 提议、等研究员确认的动作（app/agent/actions.py）。token 原样交回确认接口。"""

    action: str = "accept_suggestions"
    token: str
    count: int
    rows: list[ProposalRowOut]
    expires_at: UtcDatetime


class AskOut(BaseModel):
    question: str
    answer: str
    activities: list[CitedActivity]
    steps: list[StepOut]
    tokens: int
    chart: Chart | None = None  # 回答下面的小条形图（数字来自工具，不经过 LLM）
    # 重答一次后仍找不到出处的数（12/14 数字核对，backend/app/agent/grounding.py）：页面提醒先核对
    unverified_numbers: list[float] = []
    # 12/14 方法说明（RAG）：回答依据的小节（“文档 › 小节”）和文件路径（docs/methodology/…）
    sources: list[dict[str, str]] = []
    proposal: ProposalOut | None = None
    conversation_id: int | None = None  # 12/25 这个问答存在哪个对话里（下一问带上它）
    summarized_turns: int = 0  # 对话最早几轮已经压缩成摘要


def _check(session: Session, datapoint_id: int, body: AskIn):
    """(研究, 问题)，或出错时的响应。"""
    dp = session.get(Datapoint, datapoint_id)
    if dp is None:
        return None, api_error(
            404, "datapoint_not_found", f"Datapoint {datapoint_id} not found."
        )
    question = body.question.strip()
    if not question:
        return None, api_error(
            422, "empty_question", "Type a question about this study."
        )
    if body.conversation_id is not None:
        c = conversations.owned(session, body.conversation_id)
        if c is None or c.datapoint_id != dp.id:
            return None, api_error(
                404, "conversation_not_found", "This conversation was not found."
            )
    return (dp, question), None


def _answer(session, dp, question, body: AskIn, llm_factory, on_event=None) -> AskOut:
    """问一次（同步 / 流式共用）：记 LLM 调用、写审计日志、组装回答。LLMError 交给调用方。"""
    result, no_results = load_results(session, dp)
    conv = (
        conversations.owned(session, body.conversation_id)
        if body.conversation_id is not None
        else None
    )
    llm = None
    try:
        llm = traced(
            llm_factory(), session, dp.id, name="cradle.ask"
        )  # 每次调用 LLM 记一行（llm_call）+ OTel span
        if conv is not None:  # 12/25 历史从服务器取：最近几轮原样 + 更早的摘要
            summary, history = conversations.context(session, llm, conv)
        else:
            summary, history = None, [(h.question, h.answer) for h in body.history]
        answer = ask(
            session, dp, result, question, llm, body.page, no_results,
            history=history, on_event=on_event, summary=summary,
        )  # fmt: skip
    finally:
        if llm is not None:  # 回答完（或失败）后把这次的 LLM 调用记录写进数据库
            llm.save()
    cited = []
    for activity_id, _ in answer.activities:
        a = session.get(Activity, activity_id)
        if a is not None:
            cited.append(
                CitedActivity(activity_id=a.id, name=a.raw_name, stage=a.stage)
            )
    record(
        session,
        "datapoint",
        dp.id,
        "ask",
        None,
        {
            "question": question,
            "page": body.page,
            "follow_up": bool(history),
            "activities": [c.activity_id for c in cited],
            "tools": [s.tool for s in answer.steps],
            "unverified_numbers": answer.unverified,  # 审计日志里也能查到哪些回答有没核对上的数
            "sources": [label for label, _ in answer.sources],
            "proposed": len(answer.proposal.rows) if answer.proposal else 0,
        },
    )
    out = AskOut(
        question=question,
        answer=answer.answer,
        activities=cited,
        steps=[StepOut(tool=s.tool, args=s.args, error=s.error) for s in answer.steps],
        tokens=answer.tokens,
        unverified_numbers=answer.unverified,
        sources=[{"label": label, "path": path} for label, path in answer.sources],
        chart=_chart(session, answer.chart),
        proposal=_proposal(answer.proposal),
    )
    # 12/25 存进对话（新对话第一问时先建对话）；提议的动作不存（确认凭证会过期）
    if conv is None:
        conv = conversations.start(session, dp, question)
    conversations.save_turn(
        session, conv, question, out.answer,
        out.model_dump(mode="json", exclude={"proposal"}),
    )  # fmt: skip
    out.conversation_id = conv.id
    out.summarized_turns = conv.summary_turns
    session.commit()
    return out


def _proposal(p) -> ProposalOut | None:
    if p is None:
        return None
    return ProposalOut(
        token=p.token,
        count=len(p.rows),
        rows=[ProposalRowOut(**vars(r)) for r in p.rows],
        expires_at=p.expires_at,
    )


@router.post(
    "/datapoints/{datapoint_id}/ask",
    response_model=AskOut,
    dependencies=[rate_limit("ask")],
)
def ask_question(
    datapoint_id: int, body: AskIn, session: SessionDep, llm_factory: LLMFactoryDep
):
    checked, error = _check(session, datapoint_id, body)
    if error is not None:
        return error
    dp, question = checked
    try:
        return _answer(session, dp, question, body, llm_factory)
    except LLMError as e:
        return api_error(
            503, "llm_unavailable", f"The language model could not answer: {e}"
        )


def _sse(event: str, data) -> str:
    """一条 SSE 消息：event 一行、data 一行（JSON）、空一行结束。"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/datapoints/{datapoint_id}/ask/stream", dependencies=[rate_limit("ask")])
def ask_question_stream(
    datapoint_id: int, body: AskIn, session: SessionDep, llm_factory: LLMFactoryDep
):
    """同 /ask，但边算边推（SSE）。问答在另一个线程里跑、用自己的数据库会话，事件经队列交给响应。"""
    checked, error = _check(session, datapoint_id, body)
    if error is not None:
        return error
    question = checked[1]
    # 登录用户（app/auth.py 记在会话上）：审计日志记名字；12/18 提案凭证要用户 id，新会话里都要重新设
    bind, who = (
        session.get_bind(),
        {k: session.info[k] for k in ("actor", "user_id") if k in session.info},
    )
    session.close()  # 这次请求的会话不再用（问答在线程里用自己的会话）
    events: queue.Queue[str | None] = queue.Queue()

    def on_event(kind: str, data) -> None:
        if kind == "step":
            events.put(_sse("step", {"tool": data.tool, "args": data.args}))
        elif kind == "text":
            events.put(_sse("text", {"text": data}))
        elif kind == "reset":
            events.put(_sse("reset", {}))

    def work() -> None:
        with Session(bind) as s:
            s.info.update(who)
            try:
                dp = s.get(Datapoint, datapoint_id)
                out = _answer(s, dp, question, body, llm_factory, on_event)
                events.put(
                    _sse("done", out.model_dump(mode="json"))
                )  # mode=json：时间等转成字符串（12/18 提案的过期时间）
            except LLMError as e:
                message = f"The language model could not answer: {e}"
                events.put(
                    _sse("error", {"code": "llm_unavailable", "message": message})
                )
            except Exception:  # 别的错误也要告诉页面，不能让它一直等
                logger.exception("Streaming answer failed")
                message = "Something went wrong while answering."
                events.put(
                    _sse("error", {"code": "internal_error", "message": message})
                )
            finally:
                events.put(None)

    def stream() -> Iterator[str]:
        threading.Thread(target=work, daemon=True).start()
        while (item := events.get()) is not None:
            yield item

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        # 不缓存；X-Accel-Buffering 让 nginx 等代理不要攒着整段才转发
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _chart(session, chart: dict | None) -> Chart | None:
    """图上的活动名换回原名（发给 LLM 的是脱敏名，页面给研究员看原名）。"""
    if chart is None:
        return None
    rows = []
    for r in chart["rows"]:
        label = r["label"]
        a = session.get(Activity, r["activity_id"]) if r.get("activity_id") else None
        if a is not None:
            label = label.replace(a.name_scrubbed, a.raw_name, 1)
        rows.append(ChartRow(**{**r, "label": label}))
    # 标题里的指标代码（gwp100）换成名字（如 “climate change: GWP100”）
    title = chart["title"]
    for c in session.scalars(select(ImpactCategory)):
        if f" {c.code} " in f" {title} ":
            title = title.replace(c.code, c.name, 1)
            break
    return Chart(title=title, kind=chart["kind"], rows=rows)


# ---------- 12/18 研究员确认 / 撤销 Agent 提议的动作（human-in-the-loop，见 app/agent/actions.py） ----------


class ActionIn(BaseModel):
    token: str = Field(min_length=1, max_length=20_000)


class SkippedRow(BaseModel):
    mapping_id: int
    reason: str


class ConfirmActionOut(BaseModel):
    accepted: list[int]
    skipped: list[SkippedRow]
    undo_token: str | None  # 30 分钟内可以撤销


class UndoActionOut(BaseModel):
    reopened: list[int]
    skipped: list[SkippedRow]


def _action_error(e: actions.ActionError):
    status = {"expired": 410, "not_yours": 403}.get(e.code, 422)
    return api_error(status, f"proposal_{e.code}", str(e))


@router.post(
    "/datapoints/{datapoint_id}/ask/actions/confirm", response_model=ConfirmActionOut
)
def confirm_action(datapoint_id: int, body: ActionIn, session: SessionDep):
    """只能由页面上的 Confirm 按钮调用：模型自己没有任何会改数据的工具。"""
    if session.get(Datapoint, datapoint_id) is None:
        return api_error(
            404, "datapoint_not_found", f"Datapoint {datapoint_id} not found."
        )
    try:
        accepted, skipped, undo_token = actions.confirm(
            session, datapoint_id, body.token, session.info.get("user_id")
        )
    except actions.ActionError as e:
        return _action_error(e)
    session.commit()
    return ConfirmActionOut(
        accepted=accepted,
        skipped=[SkippedRow(**r) for r in skipped],
        undo_token=undo_token,
    )


@router.post(
    "/datapoints/{datapoint_id}/ask/actions/undo", response_model=UndoActionOut
)
def undo_action(datapoint_id: int, body: ActionIn, session: SessionDep):
    if session.get(Datapoint, datapoint_id) is None:
        return api_error(
            404, "datapoint_not_found", f"Datapoint {datapoint_id} not found."
        )
    try:
        reopened, skipped = actions.undo(
            session, datapoint_id, body.token, session.info.get("user_id")
        )
    except actions.ActionError as e:
        return _action_error(e)
    session.commit()
    return UndoActionOut(reopened=reopened, skipped=[SkippedRow(**r) for r in skipped])
