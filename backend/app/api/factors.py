"""搜索因子库（#9 审核页：Top-3 都不对时，研究员自己找一个）。

GET /api/v1/factors?q=...&source=...&limit=30

为什么不用匹配时的 BM25：BM25 每个 ecoinvent 名字只留一个地区（SG > RoW > GLO），
那是为了给 LLM 的候选不重复；研究员自己找时要能看到所有地区版本，自己挑。
所以这里是简单直接的查找：输入的每个词都要出现在因子名里（不分大小写）；也可以直接输编号（如 S0299）。
短名字排前面（越短通常越贴近要找的东西），同名的 SG、RoW、GLO 排在其他地区前面。
"""

import re

from fastapi import APIRouter, Query
from sqlalchemy import case, func, select

from app.agent.retrieve import GEO_PREF
from app.api.mappings import FactorOut, factor_out
from app.db import SessionDep
from app.models import EmissionFactor, FactorSource

router = APIRouter(prefix="/api/v1", tags=["factors"])

MAX_WORDS = 8


@router.get("/factors", response_model=list[FactorOut])
def search_factors(
    session: SessionDep,
    q: str = Query(min_length=1, max_length=200),
    source: str | None = None,
    limit: int = Query(30, ge=1, le=100),
):
    words = re.findall(r"[^\s,]+", q.lower())[:MAX_WORDS]
    query = select(EmissionFactor).join(FactorSource)
    if len(words) == 1:  # 可能是编号
        code_hit = session.scalars(
            query.where(func.lower(EmissionFactor.code) == words[0])
        ).first()
        if code_hit is not None:
            return [factor_out(code_hit)]
    for w in words:
        # 用户输入里的 % 和 _ 按普通字符找
        escaped = w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.where(
            func.lower(EmissionFactor.name).like(f"%{escaped}%", escape="\\")
        )
    if source:
        query = query.where(FactorSource.name == source)
    geo_rank = case(
        {g: i for i, g in enumerate(GEO_PREF)},
        value=EmissionFactor.geography,
        else_=len(GEO_PREF),
    )
    rows = session.scalars(
        query.order_by(
            func.length(EmissionFactor.name), EmissionFactor.name, geo_rank
        ).limit(limit)
    )
    return [factor_out(f) for f in rows]
