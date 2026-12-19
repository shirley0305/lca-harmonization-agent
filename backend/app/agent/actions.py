"""问答 Agent 动手做事：先提议，人确认后才执行（12/18，human-in-the-loop）。

为什么需要：以前问答的工具全是只读的，Agent 只会“回答”。研究员常想说一句“把把握大的都接受了”。
但让模型直接改数据有风险：模型会误解、也可能被藏在数据里的指令（提示注入）骗。

核心思想：两步提交（类比：网银转账先生成待确认的单子，你核对后输验证码才真的转）。
1. 模型只能调用 propose_accept_suggestions：确定性代码算出哪几行符合条件，生成一张“提案”，什么都不改
2. 提案 = 一张签名的凭证（itsdangerous，和登录 token 同一个密钥、不同 salt）：哪几行、各自的因子、
   谁提的、什么时候。浏览器拿着它，研究员看过具体的行、点 Confirm，才调用确认接口
3. 确认接口：验签名、15 分钟过期、必须是同一个人、同一份研究；每一行再查一次“提议之后有没有人动过”
  （审计日志里有更晚的记录就跳过）——乐观并发控制；最后走审核页现成的 accept（同一套规则、同样写审计日志）
4. 撤销也是一张凭证：只撤这次接受的、仍是这个因子、还是这个人审核的那几行

为什么用签名凭证、不建一张“待确认”表：不用改数据库、服务器重启后照样能确认、过期自动失效；
凭证改一个字签名就对不上，浏览器没法偷偷加行。
为什么不用 LangGraph 的 interrupt：问答 Agent 是自己写的循环（原生 Function Calling），不是 LangGraph 图；
“暂停 → 人确认 → 继续”这个模式一样，只是这里“继续”由确认接口完成，不需要把整个对话挂起。

MCP server 不开放这个工具：MCP 的工具全部只读（mcp_server.py）。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.mappings import _decide as decide
from app.api.mappings import latest_suggestions
from app.auth import _secret
from app.models import Activity, AuditLog, EfMapping, EmissionFactor, MappingStatus

if TYPE_CHECKING:
    from app.agent.ask import Context

PROPOSE = "propose_accept_suggestions"
PROPOSE_LIFETIME = 15 * 60  # 提案 15 分钟内有效
UNDO_LIFETIME = 30 * 60  # 撤销 30 分钟内有效
MAX_ROWS = 200  # 一张提案最多多少行
SHOW_TO_MODEL = 10  # 告诉模型的行数（其余只报条数，省 token）
SHOW_IN_CARD = 10  # 卡片上先列几行（其余 “+ N more”，可展开）
DEFAULT_MIN_CONFIDENCE = 0.9  # 和审核页“低置信度”的门槛一致

SPEC = {
    "type": "function",
    "function": {
        "name": PROPOSE,
        "description": (
            "Propose accepting the agent's suggested emission factors, either every one at or above a "
            "confidence, or for the activities named by id. This changes nothing: the researcher sees the "
            "rows with Confirm and Cancel buttons and decides. Use only when the researcher asks to "
            "accept or approve suggestions."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "min_confidence": {
                    "type": "number",
                    "minimum": 0,
                    "maximum": 1,
                    "description": "Only suggestions with at least this confidence (default 0.9).",
                },
                "activity_ids": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "Only these activities (ids from tool results).",
                },
            },
        },
    },
}


class ActionError(Exception):
    """凭证不对、过期、不是这个人的：接口返回 4xx。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _serializer(kind: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(_secret(), salt=f"cradle-ask-{kind}")


def _utc(dt: datetime) -> datetime:
    """SQLite 读回来的时间没有时区：按 UTC 补上，才能和别的时间比较。"""
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


@dataclass
class ProposalRow:
    mapping_id: int
    activity_id: int
    activity: str  # 原名（页面显示用；发给模型的是脱敏名）
    stage: str | None
    factor: str
    unit: str
    confidence: float | None


@dataclass
class Proposal:
    token: str
    rows: list[ProposalRow]
    expires_at: datetime


def _candidates(
    session: Session, datapoint_id: int
) -> list[tuple[EfMapping, EmissionFactor, float | None]]:
    """还没审核、预填的就是 Agent 第 1 名因子的行（研究员改过的、Agent 说没有合适因子的不算）。"""
    mappings = list(
        session.scalars(
            select(EfMapping)
            .join(Activity)
            .where(
                Activity.datapoint_id == datapoint_id,
                EfMapping.status == MappingStatus.SUGGESTED,
                EfMapping.chosen_factor_id.is_not(None),
            )
            .order_by(EfMapping.id)
        )
    )
    suggestions = latest_suggestions(session, mappings)
    out = []
    for m in mappings:
        first = next((s for s in suggestions[m.id] if s.rank == 1), None)
        if first is None or first.factor_id != m.chosen_factor_id:
            continue
        out.append(
            (m, session.get(EmissionFactor, m.chosen_factor_id), first.confidence)
        )
    return out


def _why_not(session: Session, datapoint_id: int, activity_id: int) -> str:
    a = session.get(Activity, activity_id)
    if a is None or a.datapoint_id != datapoint_id:
        return "not in this study"
    m = a.mapping
    if m is None:
        return "not matched yet"
    if m.status != MappingStatus.SUGGESTED:
        return "already reviewed"
    if m.chosen_factor_id is None:
        return "no suggested factor"
    return "the factor was changed from the agent's suggestion"


def propose(ctx: Context, args: dict) -> dict:
    """问答工具：算出符合条件的行、生成提案（存到 ctx.proposal），什么都不改。返回给模型的是摘要。"""
    from app.agent.ask import ToolError  # 避免循环导入

    raw = args.get("min_confidence")
    try:
        min_conf = DEFAULT_MIN_CONFIDENCE if raw is None else float(raw)
    except (TypeError, ValueError) as e:
        raise ToolError("min_confidence must be a number between 0 and 1.") from e
    if not 0 <= min_conf <= 1:
        raise ToolError("min_confidence must be a number between 0 and 1.")
    wanted = args.get("activity_ids")
    if wanted is not None:
        try:
            wanted = [int(i) for i in wanted]
        except (TypeError, ValueError) as e:
            raise ToolError(
                "activity_ids must be a list of ids from tool results."
            ) from e

    rows = _candidates(ctx.session, ctx.dp.id)
    not_eligible = []
    if wanted:
        by_activity = {m.activity_id: (m, f, c) for m, f, c in rows}
        picked = [by_activity[i] for i in dict.fromkeys(wanted) if i in by_activity]
        not_eligible = [
            {"id": i, "reason": _why_not(ctx.session, ctx.dp.id, i)}
            for i in dict.fromkeys(wanted)
            if i not in by_activity
        ]
    else:
        picked = [r for r in rows if (r[2] or 0) >= min_conf]
        picked.sort(key=lambda r: -(r[2] or 0))
    picked = picked[:MAX_ROWS]

    if not picked:
        ctx.proposal = None
        return {
            "count": 0,
            "not_eligible": not_eligible,
            "status": "Nothing to propose: no suggestion waiting for review matches. Nothing was changed.",
        }

    uid = ctx.session.info.get("user_id")
    issued = time.time()
    token = _serializer("propose").dumps(
        {
            "dp": ctx.dp.id,
            "uid": uid,
            "at": issued,
            "rows": [[m.id, f.id] for m, f, _ in picked],
        }
    )
    card = []
    for m, f, c in picked:
        a = ctx.session.get(Activity, m.activity_id)
        card.append(ProposalRow(m.id, a.id, a.raw_name, a.stage, f.name, f.unit, c))
    ctx.proposal = Proposal(
        token, card, datetime.fromtimestamp(issued + PROPOSE_LIFETIME, UTC)
    )
    shown = []
    for m, f, c in picked[:SHOW_TO_MODEL]:
        a = ctx.session.get(Activity, m.activity_id)
        shown.append(ctx.cite(a) | {"factor": f.name, "confidence": c})
    return {
        "count": len(picked),
        "min_confidence": None if wanted else min_conf,
        "activities": shown,
        "more": max(0, len(picked) - SHOW_TO_MODEL),
        "not_eligible": not_eligible,
        "status": (
            "Proposed only: nothing has been changed. The researcher sees these rows with Confirm and "
            "Cancel buttons under your answer. Say how many are proposed and ask them to check and "
            "confirm there; never say they are accepted."
        ),
    }


def _changed_since(session: Session, mapping_id: int, since: float) -> bool:
    """提议（或接受）之后，这一行在审计日志里有没有新的记录（有人动过）。"""
    after = datetime.fromtimestamp(since, UTC)
    rows = session.scalars(
        select(AuditLog.at).where(
            AuditLog.entity == "ef_mapping", AuditLog.entity_id == mapping_id
        )
    )
    return any(_utc(at) > after for at in rows)


def _load(kind: str, token: str, lifetime: int, datapoint_id: int, user_id) -> dict:
    try:
        data = _serializer(kind).loads(token, max_age=lifetime)
    except SignatureExpired as e:
        raise ActionError(
            "expired", "This proposal has expired. Ask again to get a new one."
        ) from e
    except BadSignature as e:
        raise ActionError("invalid", "This proposal is not valid.") from e
    if data.get("dp") != datapoint_id:
        raise ActionError("invalid", "This proposal is for another study.")
    if data.get("uid") != user_id:
        raise ActionError("not_yours", "This proposal was made for another user.")
    return data


def confirm(
    session: Session, datapoint_id: int, token: str, user_id
) -> tuple[list[int], list[dict[str, Any]], str | None]:
    """研究员点了 Confirm：(接受了的 mapping id, 跳过的及原因, 撤销凭证)。不 commit。"""
    data = _load("propose", token, PROPOSE_LIFETIME, datapoint_id, user_id)
    accepted, skipped = [], []
    for mapping_id, factor_id in data["rows"]:
        m = session.get(EfMapping, mapping_id)
        if m is None or m.activity.datapoint_id != datapoint_id:
            skipped.append({"mapping_id": mapping_id, "reason": "no longer exists"})
        elif _changed_since(session, m.id, data["at"]):
            skipped.append({"mapping_id": m.id, "reason": "changed since the proposal"})
        elif m.status != MappingStatus.SUGGESTED:
            skipped.append({"mapping_id": m.id, "reason": "already reviewed"})
        elif m.chosen_factor_id != factor_id:
            skipped.append(
                {"mapping_id": m.id, "reason": "the suggested factor changed"}
            )
        else:
            decide(
                session, m, "accept", audit_action="ask_accept", extra={"via": "ask"}
            )
            accepted.append(m.id)
    if not accepted:
        return accepted, skipped, None
    session.flush()
    undo = _serializer("undo").dumps(
        {
            "dp": datapoint_id,
            "uid": user_id,
            "at": time.time(),
            "rows": [
                [mid, session.get(EfMapping, mid).chosen_factor_id] for mid in accepted
            ],
        }
    )
    return accepted, skipped, undo


def undo(
    session: Session, datapoint_id: int, token: str, user_id
) -> tuple[list[int], list[dict[str, Any]]]:
    """撤销刚才通过问答接受的行：回到待审。只撤仍是同一个因子、没人再动过的。不 commit。"""
    data = _load("undo", token, UNDO_LIFETIME, datapoint_id, user_id)
    reopened, skipped = [], []
    for mapping_id, factor_id in data["rows"]:
        m = session.get(EfMapping, mapping_id)
        if m is None or m.activity.datapoint_id != datapoint_id:
            skipped.append({"mapping_id": mapping_id, "reason": "no longer exists"})
        elif _changed_since(session, m.id, data["at"]):
            skipped.append({"mapping_id": m.id, "reason": "changed since"})
        elif m.status != MappingStatus.APPROVED or m.chosen_factor_id != factor_id:
            skipped.append({"mapping_id": m.id, "reason": "no longer accepted"})
        else:
            decide(session, m, "reopen", audit_action="ask_undo", extra={"via": "ask"})
            reopened.append(m.id)
    return reopened, skipped
