"""问答对话存到服务器（12/25）：每个人只看得到自己的对话；刷新页面后接着问，也能翻以前的对话。

- GET    /api/v1/datapoints/{id}/ask/conversations   这份研究里我的对话（最近的在前，最多 30 个）
- GET    /api/v1/ask/conversations/{id}               一个对话的全部问答（页面照原样显示）
- DELETE /api/v1/ask/conversations/{id}
提问时带 conversation_id 就接着这个对话问；不带就开一个新对话（见 app/api/ask.py）。
长对话更早的部分压缩成摘要（app/agent/conversation.py），这里的 context() 负责决定带哪些。
"""

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Response
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.agent.conversation import KEEP, summarize
from app.agent.llm import LLMClient, LLMError
from app.api.errors import api_error
from app.api.mappings import _utc
from app.audit import DEFAULT_ACTOR
from app.db import SessionDep
from app.models import AskConversation, AskTurn, Datapoint, utc_now

router = APIRouter(prefix="/api/v1", tags=["ask"])
MAX_LISTED = 30


def owned(session: Session, conversation_id: int) -> AskConversation | None:
    """这个对话是不是现在登录的人的；不是（或不存在）返回 None。"""
    c = session.get(AskConversation, conversation_id)
    if c is None:
        return None
    user_id = session.info.get("user_id")
    if user_id is not None:
        return c if c.user_id == user_id else None
    return (
        c
        if c.user_id is None
        and c.created_by == session.info.get("actor", DEFAULT_ACTOR)
        else None
    )


def _mine(session: Session):
    user_id = session.info.get("user_id")
    if user_id is not None:
        return AskConversation.user_id == user_id
    return (AskConversation.user_id.is_(None)) & (
        AskConversation.created_by == session.info.get("actor", DEFAULT_ACTOR)
    )


def turns_of(session: Session, c: AskConversation) -> list[AskTurn]:
    return list(
        session.scalars(
            select(AskTurn).where(AskTurn.conversation_id == c.id).order_by(AskTurn.seq)
        )
    )


def context(
    session: Session, llm: LLMClient, c: AskConversation
) -> tuple[str | None, list[tuple[str, str]]]:
    """(摘要, 原样带的几轮)。更早的轮次比摘要多时先更新摘要；更新失败就把没进摘要的轮次原样带上（不让提问失败）。"""
    turns = turns_of(session, c)
    older = turns[:-KEEP] if len(turns) > KEEP else []
    if len(older) > c.summary_turns:
        new = older[c.summary_turns :]
        try:
            c.summary = summarize(llm, c.summary, [(t.question, t.answer) for t in new])
            c.summary_turns = len(older)
        except LLMError:
            return c.summary, [(t.question, t.answer) for t in turns[c.summary_turns :]]
    return c.summary, [(t.question, t.answer) for t in turns[c.summary_turns :]]


def start(session: Session, dp: Datapoint, question: str) -> AskConversation:
    c = AskConversation(
        datapoint_id=dp.id,
        user_id=session.info.get("user_id"),
        created_by=session.info.get("actor", DEFAULT_ACTOR),
        title=question[:200],
        summary_turns=0,
    )
    session.add(c)
    session.flush()
    return c


def save_turn(
    session: Session,
    c: AskConversation,
    question: str,
    answer: str,
    payload: dict[str, Any],
) -> None:
    seq = (
        session.scalar(
            select(func.max(AskTurn.seq)).where(AskTurn.conversation_id == c.id)
        )
        or 0
    ) + 1
    session.add(
        AskTurn(
            conversation_id=c.id,
            seq=seq,
            question=question,
            answer=answer,
            payload=payload,
        )
    )
    c.updated_at = utc_now()


class ConversationOut(BaseModel):
    id: int
    datapoint_id: int
    title: str
    turns: int
    summarized_turns: int  # 最早几轮已经压缩成摘要
    updated_at: datetime | None


class TurnOut(BaseModel):
    question: str
    answer: dict[str, Any]  # 和问答接口的回答同样的结构（不含提议的动作）


class ConversationDetail(ConversationOut):
    items: list[TurnOut]


def _out(session: Session, c: AskConversation, n: int | None = None) -> ConversationOut:
    if n is None:
        n = (
            session.scalar(
                select(func.count())
                .select_from(AskTurn)
                .where(AskTurn.conversation_id == c.id)
            )
            or 0
        )
    return ConversationOut(
        id=c.id,
        datapoint_id=c.datapoint_id,
        title=c.title,
        turns=n,
        summarized_turns=c.summary_turns,
        updated_at=_utc(c.updated_at),
    )


@router.get(
    "/datapoints/{datapoint_id}/ask/conversations", response_model=list[ConversationOut]
)
def list_conversations(datapoint_id: int, session: SessionDep):
    counts = dict(
        session.execute(
            select(AskTurn.conversation_id, func.count()).group_by(
                AskTurn.conversation_id
            )
        ).all()
    )
    rows = session.scalars(
        select(AskConversation)
        .where(AskConversation.datapoint_id == datapoint_id, _mine(session))
        .order_by(AskConversation.updated_at.desc(), AskConversation.id.desc())
        .limit(MAX_LISTED)
    )
    return [_out(session, c, counts.get(c.id, 0)) for c in rows]


@router.get("/ask/conversations/{conversation_id}", response_model=ConversationDetail)
def get_conversation(conversation_id: int, session: SessionDep):
    c = owned(session, conversation_id)
    if c is None:
        return api_error(
            404, "conversation_not_found", "This conversation was not found."
        )
    turns = turns_of(session, c)
    return ConversationDetail(
        **_out(session, c, len(turns)).model_dump(),
        items=[TurnOut(question=t.question, answer=t.payload) for t in turns],
    )


@router.delete("/ask/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: int, session: SessionDep):
    c = owned(session, conversation_id)
    if c is None:
        return api_error(
            404, "conversation_not_found", "This conversation was not found."
        )
    session.execute(delete(AskTurn).where(AskTurn.conversation_id == c.id))
    session.delete(c)
    session.commit()
    return Response(status_code=204)
