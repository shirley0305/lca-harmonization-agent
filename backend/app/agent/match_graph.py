"""因子匹配流水线（LangGraph）：prepare → recall → expand → retrieve → rank → validate →（重试）→ review → prefer → save。

  prepare   代码  读活动，脱敏；同名、同单位、同输入输出的合并成一条（已审核过的活动不再匹配）
  recall    代码  翻纠错记忆（S2，memory.py）：原题、相似的题
  expand    LLM   查询扩展，每次 EXPAND_BATCH 条；失败只是少了关键词，检索照做
  retrieve  代码  BM25 检索，每条最多 40 个候选（retrieve.py）；记忆里的因子排在最前面一定带上
  rank      LLM   每条问一次 Top-3（prompt 里带相似的纠正当例子）；同时发 WORKERS 个请求（几百条一条条问太慢）
  validate  代码  parse_ranking 防编造；不能用的回答进 pending
  review    LLM   可选（12/7）：第二个模型复核置信度 < REVIEW_BELOW 的第 1 名，不同意就换；没给复核模型时什么都不做
  prefer    代码  原题：研究员记住的因子放第 1 名，LLM 的建议顺延（LLM 失败也照样有建议）
  save      代码  ef_mapping（预填第 1 名，状态 suggested）+ mapping_suggestion（Top-3，带运行编号）；
                  没有合适因子 → no_suitable_factor；没给出建议 → quality_flag no_suggestion（重新运行会再试）

validate 之后：还有 pending 且没超过 MAX_ATTEMPTS → 回 rank 只重问这些；否则 → prefer → save。
和分类流水线（graph.py）一样：数据库会话、LLM、进度回调通过 config 传入，整次运行不 commit。
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.agent.llm import LLMClient, LLMError
from app.agent.match import (
    EXPAND_BATCH,
    EXPAND_PROMPT,
    RANK_PROMPT,
    REVIEW_BELOW,
    REVIEW_PROMPT,
    TOP_N,
    MatchItem,
    Pick,
    Ranking,
    apply_review,
    expand_prompt,
    parse_expansions,
    parse_ranking,
    parse_review,
    rank_prompt,
    review_prompt,
)
from app.agent.memory import (
    MEMORY_CONFIDENCE,
    Recall,
    exact_reason,
    load_memories,
)
from app.agent.memory import recall as recall_memory
from app.agent.retrieve import MAX_CANDIDATES, Candidate, factor_index
from app.agent.scrub import scrub
from app.models import (
    Activity,
    AgentRun,
    EfMapping,
    MappingStatus,
    MappingSuggestion,
    QualityFlag,
    RunStatus,
)

MAX_ATTEMPTS = 2
WORKERS = 4
NO_SUGGESTION = "no_suggestion"  # quality_flag.type
REVIEWED = (MappingStatus.APPROVED, MappingStatus.REJECTED)


class State(TypedDict):
    datapoint_id: int
    items: list[MatchItem]
    members: dict[int, list[int]]  # item id → 合并进来的 activity id
    recalls: dict[int, Recall]  # item id → 纠错记忆（只放翻到了的）
    expansions: dict[int, list[str]]
    candidates: dict[int, list[Candidate]]
    pending: list[int]
    raw: dict[int, dict]  # 这一轮的原始排序回答
    rankings: dict[int, Ranking]
    attempts: int
    tokens: int
    errors: list[str]


def _cfg(config: RunnableConfig, key: str):
    return config["configurable"].get(key)


def prepare(state: State, config: RunnableConfig) -> dict:
    session: Session = _cfg(config, "session")
    reviewed = select(EfMapping.activity_id).where(EfMapping.status.in_(REVIEWED))
    query = select(Activity).where(
        Activity.datapoint_id == state["datapoint_id"], Activity.id.not_in(reviewed)
    )
    if _cfg(config, "only_missing"):
        # 只补还没有建议的：上次请求失败的（no_suggestion）、或者从没匹配过的（新导入的）。
        # 已有 Top-3 的、明确说“没有合适因子”的都不动，省 token
        matched = select(EfMapping.activity_id)
        failed = select(QualityFlag.activity_id).where(
            QualityFlag.type == NO_SUGGESTION
        )
        query = query.where(Activity.id.not_in(matched) | Activity.id.in_(failed))
    activities = session.scalars(query.order_by(Activity.id))
    items: list[MatchItem] = []
    members: dict[int, list[int]] = {}
    seen: dict[tuple, int] = {}
    for a in activities:
        name = scrub(a.raw_name)
        unit = a.std_unit or a.unit
        key = (name.lower(), unit, a.flow_type)
        if key not in seen:
            seen[key] = len(items) + 1
            items.append(MatchItem(seen[key], name, unit, a.flow_type))
            members[seen[key]] = []
        members[seen[key]].append(a.id)
    return {"items": items, "members": members, "pending": [i.id for i in items]}


def recall(state: State, config: RunnableConfig) -> dict:
    memories = load_memories(_cfg(config, "session"))
    recalls = {}
    for item in state["items"] if memories else []:
        found = recall_memory(item.name, item.unit, memories)
        if found.exact or found.similar:
            recalls[item.id] = found
    return {"recalls": recalls}


def _memory_factors(found: Recall | None) -> list[Candidate]:
    if found is None:
        return []
    return ([found.exact.factor] if found.exact else []) + [
        m.factor for m in found.similar
    ]


def expand(state: State, config: RunnableConfig) -> dict:
    llm: LLMClient = _cfg(config, "llm")
    expansions, tokens, errors = {}, state["tokens"], list(state["errors"])
    items = state["items"]
    for start in range(0, len(items), EXPAND_BATCH):
        batch = items[start : start + EXPAND_BATCH]
        try:
            answer, used = llm.complete_json(EXPAND_PROMPT, expand_prompt(batch))
        except LLMError as e:
            errors.append(f"query expansion: {e}")
            continue
        expansions.update(parse_expansions(answer, batch))
        tokens += used
    return {"expansions": expansions, "tokens": tokens, "errors": errors}


def retrieve(state: State, config: RunnableConfig) -> dict:
    index = factor_index(_cfg(config, "session"))
    candidates = {}
    for i in state["items"]:
        found = index.search(i.name, i.unit, state["expansions"].get(i.id, ()))
        # 记忆里的因子放最前面：检索没找到它们也一定在候选里（总数仍不超过上限）
        remembered = _memory_factors(state["recalls"].get(i.id))
        ids = {f.id for f in remembered}
        merged = list(dict.fromkeys(remembered)) + [f for f in found if f.id not in ids]
        candidates[i.id] = merged[:MAX_CANDIDATES]
    return {"candidates": candidates}


def rank(state: State, config: RunnableConfig) -> dict:
    llm: LLMClient = _cfg(config, "llm")
    on_progress: Callable[[int, int], None] | None = _cfg(config, "on_progress")
    by_id = {i.id: i for i in state["items"]}
    total = len(state["items"])
    first_try = state["attempts"] == 0
    raw: dict[int, dict] = {}
    tokens, errors = state["tokens"], list(state["errors"])

    def ask(item_id: int) -> tuple[int, dict, int, str | None]:
        cands = state["candidates"][item_id]
        if not cands:  # 一个候选都没检索到：不用问 LLM，直接是“没有合适因子”
            return item_id, {"candidates": [], "no_suitable_factor": True,
                             "reason": "No candidate factors were found."}, 0, None  # fmt: skip
        found = state["recalls"].get(item_id)
        examples = (
            [(m.name, m.unit, m.factor.id) for m in found.similar] if found else []
        )
        try:
            answer, used = llm.complete_json(
                RANK_PROMPT, rank_prompt(by_id[item_id], cands, examples)
            )
            return item_id, answer, used, None
        except LLMError as e:
            return item_id, {}, 0, str(e)

    done = 0
    # 线程里只调用 LLM，不碰数据库会话（会话不能跨线程用）；进度在主线程里报告
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for future in as_completed([pool.submit(ask, i) for i in state["pending"]]):
            item_id, answer, used, error = future.result()
            raw[item_id] = answer
            tokens += used
            if error:
                errors.append(error)
            done += 1
            if on_progress and first_try:
                on_progress(done, total)
    return {
        "raw": raw,
        "tokens": tokens,
        "errors": errors,
        "attempts": state["attempts"] + 1,
    }


def validate(state: State) -> dict:
    rankings = dict(state["rankings"])
    for item_id, answer in state["raw"].items():
        ranking = parse_ranking(answer, state["candidates"][item_id])
        if ranking is not None:
            rankings[item_id] = ranking
    pending = [i for i in state["pending"] if i not in rankings]
    return {"rankings": rankings, "pending": pending, "raw": {}}


def route(state: State) -> str:
    return "retry" if state["pending"] and state["attempts"] < MAX_ATTEMPTS else "done"


def review(state: State, config: RunnableConfig) -> dict:
    """第二个 Agent（另一个模型）复核没把握的第 1 名。请求失败或回答不合格 → 保持原样（只是没复核）。"""
    reviewer: LLMClient | None = _cfg(config, "reviewer")
    if reviewer is None:
        return {}
    by_id = {i.id: i for i in state["items"]}
    rankings = dict(state["rankings"])
    todo = [
        i
        for i, r in rankings.items()
        if r.picks and r.picks[0].confidence < REVIEW_BELOW
    ]
    tokens, errors = state["tokens"], list(state["errors"])

    def ask(item_id: int) -> tuple[int, dict, int, str | None]:
        prompt = review_prompt(
            by_id[item_id], state["candidates"][item_id], rankings[item_id]
        )
        try:
            answer, used = reviewer.complete_json(REVIEW_PROMPT, prompt)
            return item_id, answer, used, None
        except LLMError as e:
            return item_id, {}, 0, f"review: {e}"

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for future in as_completed([pool.submit(ask, i) for i in todo]):
            item_id, answer, used, error = future.result()
            tokens += used
            if error:
                errors.append(error)
            best = parse_review(answer, state["candidates"][item_id])
            if best is not None:
                rankings[item_id] = apply_review(rankings[item_id], best)
    return {"rankings": rankings, "tokens": tokens, "errors": errors}


def prefer(state: State) -> dict:
    """原题：研究员记住的因子排第 1（FR-18 验收），LLM 的其他建议顺延到第 2、3 名。

    LLM 说“没有合适因子”或请求失败，也用记忆给出建议——研究员已经为这个活动选过因子。
    """
    rankings = dict(state["rankings"])
    for item_id, found in state["recalls"].items():
        if found.exact is None:
            continue
        memory = found.exact
        first = Pick(memory.factor, 1, MEMORY_CONFIDENCE, exact_reason(memory))
        others = rankings[item_id].picks if item_id in rankings else []
        rest = [p for p in others if p.factor.id != memory.factor.id][: TOP_N - 1]
        picks = [first] + [
            Pick(p.factor, n, p.confidence, p.reason)
            for n, p in enumerate(rest, start=2)
        ]
        rankings[item_id] = Ranking(picks=picks)
    return {"rankings": rankings}


def save(state: State, config: RunnableConfig) -> dict:
    session: Session = _cfg(config, "session")
    run_id: int = _cfg(config, "run_id")
    ids = [a for members in state["members"].values() for a in members]
    session.execute(
        delete(QualityFlag).where(
            QualityFlag.activity_id.in_(ids), QualityFlag.type == NO_SUGGESTION
        )
    )
    mappings = {
        m.activity_id: m
        for m in session.scalars(
            select(EfMapping).where(EfMapping.activity_id.in_(ids))
        )
    }
    for item in state["items"]:
        ranking = state["rankings"].get(item.id)
        for activity_id in state["members"][item.id]:
            mapping = mappings.get(activity_id)
            if mapping is None:
                mapping = EfMapping(activity_id=activity_id)
                session.add(mapping)
            mapping.status = MappingStatus.SUGGESTED
            mapping.changed_from_agent = False
            if ranking is None:  # 没给出建议：标出来，重新运行会再试
                mapping.chosen_factor_id = None
                mapping.no_suitable_factor = False
                session.add(
                    QualityFlag(
                        activity_id=activity_id,
                        type=NO_SUGGESTION,
                        message="The agent could not suggest a factor; run the matching again.",
                    )
                )
                continue
            mapping.no_suitable_factor = ranking.no_suitable_factor
            mapping.chosen_factor_id = (
                ranking.picks[0].factor.id if ranking.picks else None
            )
            session.flush()  # 新的 mapping 要先有 id
            for pick in ranking.picks:
                session.add(
                    MappingSuggestion(
                        mapping_id=mapping.id,
                        factor_id=pick.factor.id,
                        agent_run_id=run_id,
                        rank=pick.rank,
                        reason=pick.reason,
                        confidence=pick.confidence,
                    )
                )
    session.flush()
    return {}


def build_graph():
    graph = StateGraph(State)
    for name, node in [
        ("prepare", prepare),
        ("recall", recall),
        ("expand", expand),
        ("retrieve", retrieve),
        ("rank", rank),
        ("validate", validate),
        ("review", review),
        ("prefer", prefer),
        ("save", save),
    ]:
        graph.add_node(name, node)
    graph.add_edge(START, "prepare")
    graph.add_edge("prepare", "recall")
    graph.add_edge("recall", "expand")
    graph.add_edge("expand", "retrieve")
    graph.add_edge("retrieve", "rank")
    graph.add_edge("rank", "validate")
    graph.add_conditional_edges("validate", route, {"retry": "rank", "done": "review"})
    graph.add_edge("review", "prefer")
    graph.add_edge("prefer", "save")
    graph.add_edge("save", END)
    return graph.compile()


GRAPH = build_graph()


@dataclass
class MatchingRun:
    run_id: int
    activities: int
    suggested: int  # 有 Top-3 的活动条数
    no_suitable: int
    no_suggestion: int  # 请求失败、没给出建议的
    items: int  # 合并后问 LLM 的条数
    tokens: int
    rankings: dict[int, Ranking] = field(
        default_factory=dict
    )  # item id → 结果（评估脚本用）
    members: dict[int, list[int]] = field(default_factory=dict)
    candidates: dict[int, list[Candidate]] = field(default_factory=dict)  # 评估召回率用
    errors: list[str] = field(default_factory=list)


def run_matching(
    session: Session,
    datapoint_id: int,
    llm: LLMClient,
    run: AgentRun | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    only_missing: bool = False,
    reviewer: LLMClient | None = None,
) -> MatchingRun:
    """为一个 datapoint 还没审核过的活动匹配因子（重新运行会覆盖上一次的建议）。不 commit。

    only_missing=True：只处理还没有建议的活动（请求失败的、从没匹配过的）。
    reviewer：可选的第二个模型，复核没把握的第 1 名（review 节点；目前只有评估脚本用）。
    """
    if run is None:
        run = AgentRun(datapoint_id=datapoint_id, kind="match")
        session.add(run)
    run.status = RunStatus.RUNNING
    run.model = llm.model
    session.flush()
    empty: dict = {}
    state = GRAPH.invoke(
        {
            "datapoint_id": datapoint_id,
            "items": [],
            "members": {},
            "recalls": {},
            "expansions": empty,
            "candidates": {},
            "pending": [],
            "raw": {},
            "rankings": {},
            "attempts": 0,
            "tokens": 0,
            "errors": [],
        },
        config={
            "configurable": {
                "session": session,
                "llm": llm,
                "on_progress": on_progress,
                "run_id": run.id,
                "only_missing": only_missing,
                "reviewer": reviewer,
            }
        },
    )
    members, rankings = state["members"], state["rankings"]

    def count(pred) -> int:
        return sum(len(members[i]) for i in members if pred(rankings.get(i)))

    run.status = RunStatus.SUCCEEDED
    run.tokens = state["tokens"]
    run.total = run.processed = len(state["items"])
    run.finished_at = datetime.now(UTC)
    if state["errors"]:
        run.error = "; ".join(dict.fromkeys(state["errors"]))[:1000]
    session.flush()
    return MatchingRun(
        run_id=run.id,
        activities=sum(len(m) for m in members.values()),
        suggested=count(lambda r: r is not None and bool(r.picks)),
        no_suitable=count(lambda r: r is not None and r.no_suitable_factor),
        no_suggestion=count(lambda r: r is None),
        items=len(state["items"]),
        tokens=state["tokens"],
        rankings=rankings,
        members=members,
        candidates=state["candidates"],
        errors=state["errors"],
    )
