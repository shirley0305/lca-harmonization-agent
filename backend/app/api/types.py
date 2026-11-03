"""接口返回用的小类型。

UtcDatetime：数据库里的时间都是 UTC，但 SQLite 读回来时丢了时区标记（2026-10-26T09:11:25，没有 “Z”），
浏览器会把它当成本地时间，在新加坡就早了 8 小时（10/26 UI 检查发现：Agent 运行时间、项目创建时间）。
用这个类型声明的字段，没有时区的一律补上 UTC，返回时带 “Z”。

GhgScopeOut：一条活动的 GHG scope（FR-35），活动清单和改类别的接口都返回它。
"""

from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel

from app.ghg_scope import GhgScope, label


def as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


UtcDatetime = Annotated[datetime, AfterValidator(as_utc)]


class GhgScopeOut(BaseModel):
    code: str  # "1"、"2"、"3.7"
    label: str  # "Scope 3 · 7 Employee commuting"
    reason: str
    sure: bool  # False = 规则拿不准（车是不是公司的），请研究员确认
    by: str  # rule / researcher


def ghg_out(g: GhgScope | None) -> GhgScopeOut | None:
    if g is None:
        return None
    return GhgScopeOut(
        code=g.code, label=label(g.code), reason=g.reason, sure=g.sure, by=g.by
    )
