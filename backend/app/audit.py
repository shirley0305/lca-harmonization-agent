"""审计日志（FR-15、NFR-06）：每一次改动写一条 audit_log，和改动本身在同一个事务里。

为什么要“同一个事务”：先改映射、后写日志的话，中间出错就会出现“改了但没记录”。
放在同一次 commit 里，要么两样都保存，要么两样都不保存（类比银行转账：扣款和入账必须一起成功）。

所以这里只 session.add，不 commit——由调用的接口在改完数据后一起 commit。
"""

from typing import Any

from sqlalchemy.orm import Session

from app.models import AuditLog

# 没有登录用户时（后台任务、命令行脚本）记成这个名字；接口请求记登录用户的姓名（见 app/auth.py）
DEFAULT_ACTOR = "researcher"


def record(
    session: Session,
    entity: str,
    entity_id: int,
    action: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    actor: str | None = None,
) -> None:
    # 不传 actor 时用这次请求的登录用户（app/auth.py 把姓名记在 session.info 上）
    actor = actor or session.info.get("actor", DEFAULT_ACTOR)
    session.add(
        AuditLog(
            entity=entity,
            entity_id=entity_id,
            action=action,
            before=before,
            after=after,
            actor=actor,
        )
    )
