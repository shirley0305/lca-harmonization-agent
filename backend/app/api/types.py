"""接口返回用的小类型。

UtcDatetime：数据库里的时间都是 UTC，但 SQLite 读回来时丢了时区标记（2026-10-26T09:11:25，没有 “Z”），
浏览器会把它当成本地时间，在新加坡就早了 8 小时（10/26 UI 检查发现：Agent 运行时间、项目创建时间）。
用这个类型声明的字段，没有时区的一律补上 UTC，返回时带 “Z”。
"""

from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator


def as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


UtcDatetime = Annotated[datetime, AfterValidator(as_utc)]
