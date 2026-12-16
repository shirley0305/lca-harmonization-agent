"""因子库：搜索、按来源筛选、研究员自己加因子。

GET  /api/v1/factors?q=...&source=...&limit=30   搜索（审核页：Top-3 都不对时自己找一个；Emission factors 页）
GET  /api/v1/factor-sources                       每个来源和因子数（Emission factors 页的来源筛选，只列库里有的）
POST /api/v1/factors                              加一个因子（12/15，Emission factors 页的 Add a factor；
                                                   和审核页的 “Enter a factor” 同一套：来源 Researcher-entered、编号 M0001…）

只有 q 也行、只有 source 也行（如只看 Researcher-entered）；两个都没有 → 空列表。
不能修改或删除因子：结果、导出、审计都引用它（用户 12/14 定：只加不改）。

为什么不用匹配时的 BM25：BM25 每个 ecoinvent 名字只留一个地区（SG > RoW > GLO），
那是为了给 LLM 的候选不重复；研究员自己找时要能看到所有地区版本，自己挑。
所以这里是简单直接的查找：输入的每个词都要出现在因子名里（不分大小写）；也可以直接输编号（如 S0299）。
短名字排前面（越短通常越贴近要找的东西），同名的 SG、RoW、GLO 排在其他地区前面。
"""

import re

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import case, func, select

from app.agent.retrieve import GEO_PREF
from app.api.errors import api_error
from app.api.mappings import FactorOut, factor_out
from app.audit import record
from app.db import SessionDep
from app.manual_factor import ManualFactorIn, UnknownCategory, create_manual_factor
from app.models import EmissionFactor, FactorSource

router = APIRouter(prefix="/api/v1", tags=["factors"])

MAX_WORDS = 8


@router.get("/factors", response_model=list[FactorOut])
def search_factors(
    session: SessionDep,
    q: str | None = Query(None, max_length=200),
    source: str | None = None,
    limit: int = Query(30, ge=1, le=100),
):
    words = re.findall(r"[^\s,]+", (q or "").lower())[:MAX_WORDS]
    if not words and not source:
        return []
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


class SourceOut(BaseModel):
    name: str
    factors: int


@router.get("/factor-sources", response_model=list[SourceOut])
def factor_sources(session: SessionDep):
    rows = session.execute(
        select(FactorSource.name, func.count(EmissionFactor.id))
        .join(EmissionFactor)
        .group_by(FactorSource.name)
        .order_by(FactorSource.name)
    )
    return [SourceOut(name=n, factors=c) for n, c in rows]


@router.post("/factors", response_model=FactorOut, status_code=201)
def add_factor(session: SessionDep, body: ManualFactorIn):
    try:
        factor = create_manual_factor(session, body)
    except UnknownCategory as e:
        session.rollback()
        return api_error(422, "unknown_category", f"Unknown impact category: {e}.")
    record(
        session,
        "emission_factor",
        factor.id,
        "create",
        None,
        {
            "code": factor.code,
            "name": factor.name,
            "unit": factor.unit,
            "geography": factor.geography,
            "values": body.values,
            "reference": factor.derivation_note,
        },
    )
    session.commit()
    return factor_out(factor)
