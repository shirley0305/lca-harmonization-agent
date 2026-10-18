"""分类流水线（LangGraph）：prepare → classify → validate →（重试）→ save。

  prepare   代码  读这个 datapoint 的活动，脱敏，同名同单位同阶段的合并成一条
  classify  LLM   每 BATCH_SIZE 条发一次请求
  validate  代码  只收合法的回答（见 classify.parse）；不合法 / 漏掉的进 pending
  save      代码  写 activity.category（和缺失的 flow_type）；分不出来的留空并加一条 quality_flag

validate 之后的条件边：还有 pending 且没超过 MAX_ATTEMPTS → 回 classify 只重问这些；否则 → save。
数据库会话和 LLM 不放进 State（State 只放数据），而是运行时通过 config 传给节点，
所以测试可以换成内存数据库和 FakeLLM。整次运行不 commit，由调用方决定。
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.agent.classify import (
    BATCH_SIZE,
    SYSTEM_PROMPT,
    Classification,
    Item,
    parse,
    user_prompt,
)
from app.agent.llm import LLMClient, LLMError
from app.agent.scrub import scrub
from app.models import Activity, AgentRun, QualityFlag, RunStatus

MAX_ATTEMPTS = 2  # 第一次 + 重试一次
UNCLASSIFIED = "unclassified"  # quality_flag.type


class State(TypedDict):
    datapoint_id: int
    items: list[Item]
    members: dict[int, list[int]]  # item id → 合并进来的 activity id
    pending: list[int]  # 还要问 LLM 的 item id
    raw: list[tuple[list[int], dict]]  # 这一轮的原始回答：(问了哪些 id, LLM 回的 JSON)
    answers: dict[int, Classification]
    attempts: int
    tokens: int
    errors: list[str]


def _session(config: RunnableConfig) -> Session:
    return config["configurable"]["session"]


def _llm(config: RunnableConfig) -> LLMClient:
    return config["configurable"]["llm"]


def prepare(state: State, config: RunnableConfig) -> dict:
    query = select(Activity).where(Activity.datapoint_id == state["datapoint_id"])
    if config["configurable"].get(
        "only_missing"
    ):  # 只补还没分类的（不重跑已经分好的，省 token）
        query = query.where(Activity.category.is_(None))
    activities = _session(config).scalars(query.order_by(Activity.id))
    items: list[Item] = []
    members: dict[int, list[int]] = {}
    seen: dict[tuple, int] = {}
    for a in activities:
        name = scrub(a.raw_name)
        unit = a.std_unit or a.unit
        key = (name.lower(), unit, (a.stage or "").lower(), a.flow_type)
        if key not in seen:
            seen[key] = len(items) + 1
            items.append(Item(seen[key], name, unit, a.stage, a.flow_type))
            members[seen[key]] = []
        members[seen[key]].append(a.id)
    return {"items": items, "members": members, "pending": [i.id for i in items]}


def classify(state: State, config: RunnableConfig) -> dict:
    llm = _llm(config)
    on_progress = config["configurable"].get("on_progress")  # 可选：每批之后报告进度
    by_id = {i.id: i for i in state["items"]}
    asking = [by_id[i] for i in state["pending"]]
    total = len(state["items"])
    raw, tokens, errors = [], state["tokens"], list(state["errors"])
    first_try = state["attempts"] == 0
    for start in range(0, len(asking), BATCH_SIZE):
        batch = asking[start : start + BATCH_SIZE]
        try:
            answer, used = llm.complete_json(SYSTEM_PROMPT, user_prompt(batch))
        except LLMError as e:  # 这一批没回答：记下来，validate 会把它们留在 pending
            errors.append(str(e))
            answer, used = {}, 0
        raw.append(([i.id for i in batch], answer))
        tokens += used
        if on_progress and first_try:  # 重试那一轮不再推进度条
            on_progress(min(start + BATCH_SIZE, total), total)
    return {
        "raw": raw,
        "tokens": tokens,
        "errors": errors,
        "attempts": state["attempts"] + 1,
    }


def validate(state: State) -> dict:
    by_id = {i.id: i for i in state["items"]}
    answers = dict(state["answers"])
    for asked, answer in state["raw"]:
        answers.update(parse(answer, [by_id[i] for i in asked]))
    pending = [i for i in state["pending"] if i not in answers]
    return {"answers": answers, "pending": pending, "raw": []}


def route(state: State) -> str:
    if state["pending"] and state["attempts"] < MAX_ATTEMPTS:
        return "retry"
    return "done"


def save(state: State, config: RunnableConfig) -> dict:
    session = _session(config)
    ids = [a for members in state["members"].values() for a in members]
    session.execute(  # 上一次运行留下的“分不出来”标记先清掉
        delete(QualityFlag).where(
            QualityFlag.activity_id.in_(ids), QualityFlag.type == UNCLASSIFIED
        )
    )
    activities = {
        a.id: a for a in session.scalars(select(Activity).where(Activity.id.in_(ids)))
    }
    for item in state["items"]:
        result = state["answers"].get(item.id)
        for activity_id in state["members"][item.id]:
            activity = activities[activity_id]
            if result is None:
                activity.category = None
                session.add(
                    QualityFlag(
                        activity_id=activity_id,
                        type=UNCLASSIFIED,
                        message="The agent could not classify this activity; choose a category.",
                    )
                )
                continue
            activity.category = result.category
            if activity.flow_type is None and result.flow_type:
                activity.flow_type = result.flow_type
    session.flush()
    return {}


def build_graph():
    graph = StateGraph(State)
    graph.add_node("prepare", prepare)
    graph.add_node("classify", classify)
    graph.add_node("validate", validate)
    graph.add_node("save", save)
    graph.add_edge(START, "prepare")
    graph.add_edge("prepare", "classify")
    graph.add_edge("classify", "validate")
    graph.add_conditional_edges(
        "validate", route, {"retry": "classify", "done": "save"}
    )
    graph.add_edge("save", END)
    return graph.compile()


GRAPH = build_graph()


@dataclass
class ClassificationRun:
    run_id: int
    activities: int
    classified: int  # 分好类的活动条数
    unclassified: int
    llm_requests_items: int  # 合并后问 LLM 的条数
    tokens: int
    errors: list[str] = field(default_factory=list)


def run_classification(
    session: Session,
    datapoint_id: int,
    llm: LLMClient,
    run: AgentRun | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    only_missing: bool = False,
) -> ClassificationRun:
    """给一个 datapoint 的活动分类（重新运行会覆盖上一次的结果）。不 commit。

    only_missing=True：只处理还没有类别的活动（上次分不出来的、后来新导入的）。

    run：接口已经建好的运行记录（后台运行时）；不给就新建一条（脚本、测试）。
    on_progress(已处理, 总数)：每批请求之后调用，后台运行用它更新进度。
    """
    if run is None:
        run = AgentRun(datapoint_id=datapoint_id, kind="classify")
        session.add(run)
    run.status = RunStatus.RUNNING
    run.model = llm.model
    session.flush()
    state = GRAPH.invoke(
        {
            "datapoint_id": datapoint_id,
            "items": [],
            "members": {},
            "pending": [],
            "raw": [],
            "answers": {},
            "attempts": 0,
            "tokens": 0,
            "errors": [],
        },
        config={
            "configurable": {
                "session": session,
                "llm": llm,
                "on_progress": on_progress,
                "only_missing": only_missing,
            }
        },
    )
    members = state["members"]
    total = sum(len(m) for m in members.values())
    classified = sum(len(members[i]) for i in state["answers"])
    run.status = RunStatus.SUCCEEDED
    run.tokens = state["tokens"]
    run.total = run.processed = len(state["items"])
    if state["errors"]:  # 部分请求失败：运行算完成，但把原因留给研究员看
        run.error = "; ".join(dict.fromkeys(state["errors"]))[:1000]
    run.finished_at = datetime.now(UTC)
    session.flush()
    return ClassificationRun(
        run_id=run.id,
        activities=total,
        classified=classified,
        unclassified=total - classified,
        llm_requests_items=len(state["items"]),
        tokens=state["tokens"],
        errors=state["errors"],
    )
