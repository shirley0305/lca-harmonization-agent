"""问答回答的 👍 / 👎 → 候选评估题 → 研究员确认后进问答测试集（11 的加项，12/25）。

为什么：问答评估的 30 道题是开发时自己想的；研究员真用时问了什么、哪里答错了，系统原来记不下来。
这里把真实的问题收进来，研究员确认后，scripts/evaluate_ask.py 每次都会连同原来的题一起跑它
（业内叫 badcase 回流：线上的坏例子变成回归测试）。

- POST /api/v1/datapoints/{id}/ask/feedback   评价一条回答（所有登录用户，审核人也可以）
- GET  /api/v1/ask-feedback?status=new        列表 + 各状态条数 + 可选的工具名
- POST /api/v1/ask-feedback/{id}/add          进测试集：应该用的工具、回答里必须有的数（研究员 / 管理员）
- POST /api/v1/ask-feedback/{id}/dismiss      忽略
- POST /api/v1/ask-feedback/{id}/reopen       放回待审核
审核动作写审计日志。题目只在本机数据库，不进公开仓库。
"""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app import audit
from app.agent.ask import TOOLS
from app.api.errors import api_error
from app.api.mappings import _utc
from app.auth import require_editor
from app.db import SessionDep
from app.models import AskFeedback, Datapoint, utc_now

router = APIRouter(prefix="/api/v1", tags=["ask-feedback"])
EDITOR = [Depends(require_editor)]

Reason = Literal["wrong_number", "wrong_activity", "not_answered", "other"]
Status = Literal["new", "added", "dismissed"]


class FeedbackIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    answer: str = Field(max_length=8000)
    tools: list[str] = Field(default_factory=list, max_length=20)
    activity_ids: list[int] = Field(default_factory=list, max_length=50)
    rating: Literal["up", "down"]
    reason: Reason | None = None
    comment: str | None = Field(default=None, max_length=2000)


class AddIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)  # 可以顺手改写得更清楚
    expected_tools: list[str] = Field(default_factory=list, max_length=10)
    expected_numbers: list[float] = Field(default_factory=list, max_length=10)


class FeedbackOut(BaseModel):
    id: int
    datapoint_id: int
    study: str  # “项目 / 研究”
    question: str
    answer: str
    tools: list[str]
    activity_ids: list[int]
    rating: str
    reason: str | None
    comment: str | None
    status: str
    expected_tools: list[str] | None
    expected_numbers: list[float] | None
    created_by: str
    created_at: datetime | None
    reviewed_by: str | None
    reviewed_at: datetime | None


class FeedbackList(BaseModel):
    counts: dict[str, int]  # new / added / dismissed / up / down
    tools: list[str]  # 问答 Agent 现在有的工具（进测试集时选）
    items: list[FeedbackOut]


def _out(f: AskFeedback, study: str) -> FeedbackOut:
    return FeedbackOut(
        id=f.id,
        datapoint_id=f.datapoint_id,
        study=study,
        question=f.question,
        answer=f.answer,
        tools=f.tools,
        activity_ids=f.activity_ids,
        rating=f.rating,
        reason=f.reason,
        comment=f.comment,
        status=f.status,
        expected_tools=f.expected_tools,
        expected_numbers=f.expected_numbers,
        created_by=f.created_by,
        created_at=_utc(f.created_at),
        reviewed_by=f.reviewed_by,
        reviewed_at=_utc(f.reviewed_at),
    )


def _study(dp: Datapoint) -> str:
    return f"{dp.project.name} / {dp.name}"


@router.post(
    "/datapoints/{datapoint_id}/ask/feedback",
    response_model=FeedbackOut,
    status_code=201,
)
def rate_answer(datapoint_id: int, body: FeedbackIn, session: SessionDep):
    dp = session.get(Datapoint, datapoint_id)
    if dp is None:
        return api_error(
            404, "datapoint_not_found", f"Datapoint {datapoint_id} not found."
        )
    f = AskFeedback(
        datapoint_id=dp.id,
        question=body.question.strip(),
        answer=body.answer,
        tools=[t for t in body.tools if t in TOOLS],
        activity_ids=body.activity_ids,
        rating=body.rating,
        reason=body.reason if body.rating == "down" else None,
        comment=(body.comment or "").strip() or None,
        status="new",
        created_by=session.info.get("actor", audit.DEFAULT_ACTOR),
    )
    session.add(f)
    session.commit()
    return _out(f, _study(dp))


@router.get("/ask-feedback", response_model=FeedbackList)
def list_feedback(session: SessionDep, status: Status = "new"):
    counts = dict(
        session.execute(
            select(AskFeedback.status, func.count()).group_by(AskFeedback.status)
        ).all()
    )
    counts |= dict(
        session.execute(
            select(AskFeedback.rating, func.count()).group_by(AskFeedback.rating)
        ).all()
    )
    rows = session.execute(
        select(AskFeedback, Datapoint)
        .join(Datapoint, Datapoint.id == AskFeedback.datapoint_id)
        .where(AskFeedback.status == status)
        .order_by(AskFeedback.id.desc())
    ).all()
    return FeedbackList(
        counts={
            k: counts.get(k, 0) for k in ("new", "added", "dismissed", "up", "down")
        },
        tools=sorted(TOOLS),
        items=[_out(f, _study(dp)) for f, dp in rows],
    )


def _review(session, feedback_id: int, status: str, **changes):
    f = session.get(AskFeedback, feedback_id)
    if f is None:
        return api_error(
            404, "feedback_not_found", f"Feedback {feedback_id} not found."
        )
    before = {"status": f.status}
    f.status = status
    for k, v in changes.items():
        setattr(f, k, v)
    f.reviewed_by = session.info.get("actor", audit.DEFAULT_ACTOR)
    f.reviewed_at = utc_now()
    audit.record(
        session, "ask_feedback", f.id, status, before, {"status": status, **changes}
    )
    session.commit()
    return _out(f, _study(session.get(Datapoint, f.datapoint_id)))


@router.post(
    "/ask-feedback/{feedback_id}/add", response_model=FeedbackOut, dependencies=EDITOR
)
def add_to_test_set(feedback_id: int, body: AddIn, session: SessionDep):
    unknown = [t for t in body.expected_tools if t not in TOOLS]
    if unknown:
        return api_error(422, "unknown_tool", f"Unknown tools: {', '.join(unknown)}.")
    return _review(
        session,
        feedback_id,
        "added",
        question=body.question.strip(),
        expected_tools=body.expected_tools,
        expected_numbers=body.expected_numbers,
    )


@router.post(
    "/ask-feedback/{feedback_id}/dismiss",
    response_model=FeedbackOut,
    dependencies=EDITOR,
)
def dismiss(feedback_id: int, session: SessionDep):
    return _review(session, feedback_id, "dismissed")


@router.post(
    "/ask-feedback/{feedback_id}/reopen",
    response_model=FeedbackOut,
    dependencies=EDITOR,
)
def reopen(feedback_id: int, session: SessionDep):
    return _review(session, feedback_id, "new")
