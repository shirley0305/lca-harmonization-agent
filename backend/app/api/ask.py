"""研究问答接口（C1，FR-22）：POST /api/v1/datapoints/{id}/ask  {"question": "...", "page": "inventory"}

page = 研究员在哪一页提问（overview / goal_scope / inventory / review / results，可不填）。
还没有结果（Goal & Scope 没填完、没有接受过的因子）也能问：用到结果的工具会告诉 LLM 原因。

Agent 见 app/agent/ask.py（planner + tools：LLM 选工具，工具是确定性代码，数字只来自工具）。
回答：一段文字、它依据的活动（只留工具结果里出现过的）、查了哪些工具（页面上可以展开看）、用了多少 token。
同步返回（真实 LLM 一般 5–20 秒）；审核人也能问（只读）。每次提问记审计日志（问题和依据的活动，不记回答全文）。
"""

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.agent.ask import MAX_QUESTION, ask
from app.agent.llm import LLMError
from app.api.errors import api_error
from app.api.runs import LLMFactoryDep
from app.audit import record
from app.db import SessionDep
from app.lcia import GoalScopeIncomplete, calculate
from app.models import Activity, Datapoint, ImpactCategory

router = APIRouter(prefix="/api/v1", tags=["ask"])


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION)
    page: str | None = Field(default=None, max_length=30)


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


class AskOut(BaseModel):
    question: str
    answer: str
    activities: list[CitedActivity]
    steps: list[StepOut]
    tokens: int
    chart: Chart | None = None  # 回答下面的小条形图（数字来自工具，不经过 LLM）


@router.post("/datapoints/{datapoint_id}/ask", response_model=AskOut)
def ask_question(
    datapoint_id: int, body: AskIn, session: SessionDep, llm_factory: LLMFactoryDep
):
    dp = session.get(Datapoint, datapoint_id)
    if dp is None:
        return api_error(
            404, "datapoint_not_found", f"Datapoint {datapoint_id} not found."
        )
    question = body.question.strip()
    if not question:
        return api_error(422, "empty_question", "Type a question about this study.")
    result, no_results = None, ""
    try:
        result = calculate(session, dp)
        if not any(c.coverage.with_value for c in result.categories):
            result, no_results = (
                None,
                "no emission factor has been approved yet (Review page)",
            )
    except GoalScopeIncomplete:
        no_results = "the functional unit, reference amount or impact categories are not set (Goal & Scope page)"
    try:
        answer = ask(
            session, dp, result, question, llm_factory(), body.page, no_results
        )
    except LLMError as e:
        return api_error(
            503, "llm_unavailable", f"The language model could not answer: {e}"
        )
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
            "activities": [c.activity_id for c in cited],
            "tools": [s.tool for s in answer.steps],
        },
    )
    session.commit()
    return AskOut(
        question=question,
        answer=answer.answer,
        activities=cited,
        steps=[StepOut(tool=s.tool, args=s.args, error=s.error) for s in answer.steps],
        tokens=answer.tokens,
        chart=_chart(session, answer.chart),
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
