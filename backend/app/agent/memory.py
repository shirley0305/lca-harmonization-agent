"""纠错记忆（Should S2，FR-18）：研究员改过的因子，以后匹配时复用。

类比“错题本”：研究员每纠正一次 Agent，就记一条“这种活动 → 这个因子”。下次匹配时先翻错题本：
- 原题（规范化后同名、同单位）：代码直接把记住的因子放到第 1 名（match_graph 的 prefer 节点），
  不交给 LLM——这是研究员已经做过的判断，FR-18 的验收标准就是“重新运行时纠正的因子排第一”
- 相似的题（词语重合度够高）：只当参考例子。它们的因子一定加进候选（不会因为检索漏掉），
  并在排序 prompt 里列出来，由 LLM 判断这条活动是不是同一类东西

什么时候记（remember，审核接口调用）：
- 研究员最后选的因子 ≠ Agent 的第 1 名（changed_from_agent）→ 记下或改成这个因子（以最新一次为准）
- 研究员接受的因子正好是已记住的那个 → times_used + 1（被再次确认）
- “没有合适因子”不记：表里每条记忆都指向一个因子

记的都是脱敏后的活动名（scrub），不含客户信息；发给 LLM 的例子也只有活动名、单位和候选编号。
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.retrieve import Candidate, tokens
from app.agent.scrub import scrub
from app.audit import DEFAULT_ACTOR
from app.models import (
    Activity,
    CorrectionMemory,
    EfMapping,
    EmissionFactor,
    FactorSource,
)

MAX_SIMILAR = 3  # 每条活动最多带几个相似例子
MIN_SIMILARITY = 0.5  # 词语重合度（Jaccard）至少这么高才算“相似”
MEMORY_CONFIDENCE = (
    0.95  # 原题直接用记忆时给的置信度（≥ 审核门槛 0.9：研究员自己定过的）
)


def normalize(name: str) -> str:
    """规范化活动名：小写、去标点和虚词、复数变单数（和检索用同一套分词）。

    "Laptops (for staff)" 和 "laptop staff" 算同一个活动。
    """
    return " ".join(tokens(name))


def memory_unit(unit: str | None) -> str:
    return unit or ""


def activity_key(activity: Activity) -> tuple[str, str]:
    """一条活动在错题本里的“题目”：规范化的脱敏名字 + 标准单位（和匹配时合并的口径一致）。"""
    return normalize(scrub(activity.raw_name)), memory_unit(
        activity.std_unit or activity.unit
    )


def remember(session: Session, mapping: EfMapping) -> CorrectionMemory | None:
    """审核后调用（不 commit，和审核、审计日志在同一个事务里）。返回写入或更新的记忆。"""
    if mapping.chosen_factor_id is None:  # 没有合适因子 / 重新打开
        return None
    activity = session.get(Activity, mapping.activity_id)
    if activity is None:
        return None
    name_norm, unit = activity_key(activity)
    if not name_norm:
        return None
    memory = session.scalars(
        select(CorrectionMemory).where(
            CorrectionMemory.activity_name_norm == name_norm,
            CorrectionMemory.unit == unit,
        )
    ).first()
    actor = session.info.get("actor", DEFAULT_ACTOR)
    if memory is not None and memory.factor_id == mapping.chosen_factor_id:
        memory.times_used += 1  # 同一个因子再次被选（纠正或确认）
    elif mapping.changed_from_agent:
        if memory is None:
            memory = CorrectionMemory(activity_name_norm=name_norm, unit=unit)
            session.add(memory)
        memory.factor_id = (
            mapping.chosen_factor_id
        )  # 新纠正，或改了主意（以最新一次为准）
        memory.times_used = 1
    else:
        return None  # 接受了 Agent 的第 1 名，又没有对应的记忆：不是纠正，不记
    memory.activity_name = scrub(activity.raw_name)[:500]
    memory.updated_by = actor
    session.flush()
    return memory


@dataclass(frozen=True)
class Memory:
    """匹配时用的一条记忆（从数据库读出来，和会话脱钩，可以放进流水线的状态里）。"""

    id: int
    key: str  # 规范化的名字
    name: str
    unit: str
    factor: Candidate
    times_used: int


@dataclass(frozen=True)
class Recall:
    exact: Memory | None  # 原题
    similar: tuple[Memory, ...] = ()  # 相似的题，重合度从高到低


def load_memories(session: Session) -> list[Memory]:
    rows = session.execute(
        select(
            CorrectionMemory,
            EmissionFactor.code,
            EmissionFactor.name,
            EmissionFactor.unit,
            EmissionFactor.geography,
            FactorSource.name,
            EmissionFactor.reference_product,
        )
        .join(EmissionFactor, CorrectionMemory.factor_id == EmissionFactor.id)
        .join(FactorSource)
        .order_by(CorrectionMemory.id)
    )
    out = []
    for m, *factor in rows:
        out.append(
            Memory(
                id=m.id,
                key=m.activity_name_norm,
                name=m.activity_name or m.activity_name_norm,
                unit=m.unit,
                factor=Candidate(m.factor_id, *factor),
                times_used=m.times_used,
            )
        )
    return out


def similarity(a: str, b: str) -> float:
    """两个规范化名字的词语重合度（Jaccard：共有的词 / 全部的词），0–1。"""
    sa, sb = set(a.split()), set(b.split())
    return len(sa & sb) / len(sa | sb) if sa and sb else 0.0


def recall(name: str, unit: str | None, memories: list[Memory]) -> Recall:
    """为一条活动翻错题本。相似的题要同单位（单位不同，选的因子通常也不同）。"""
    key, unit = normalize(name), memory_unit(unit)
    exact = None
    scored = []
    for m in memories:
        if m.unit != unit:
            continue
        if m.key == key:
            exact = m
            continue
        score = similarity(key, m.key)
        if score >= MIN_SIMILARITY:
            scored.append((score, m.times_used, m))
    scored.sort(key=lambda t: (-t[0], -t[1], t[2].id))
    return Recall(exact, tuple(m for _, _, m in scored[:MAX_SIMILAR]))


def exact_reason(memory: Memory) -> str:
    times = "once" if memory.times_used == 1 else f"{memory.times_used} times"
    return (
        "From the researcher's earlier correction: this factor was chosen for the "
        f"same activity before ({times})."
    )
