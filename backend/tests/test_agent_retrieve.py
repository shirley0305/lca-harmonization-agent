"""测试检索（因子匹配第一段）：BM25 候选、地区去重、名额、LLM 关键词补充。因子都是虚构的。"""

import pytest
from sqlalchemy.orm import Session
from test_factor_import import FILES

from app.agent import retrieve
from app.agent.retrieve import (
    Candidate,
    FactorIndex,
    clean_query,
    factor_index,
    tokens,
    with_synonyms,
)
from app.db import Base, make_engine
from app.factor_import import import_factors


def eco(i, name, geo="GLO", unit="kg"):
    return Candidate(i, f"E{i:05d}", name, unit, geo, "ecoinvent")


def local(i, name, unit="kg"):
    return Candidate(i, f"S{i:04d}", name, unit, "SG", "SEFR")


FACTORS = [
    eco(1, "market for computer, laptop", "GLO", "unit"),
    eco(2, "market for computer, laptop", "RoW", "unit"),  # 同名不同地区 → 只留 RoW
    eco(3, "market for display, liquid crystal, 17 inches", "GLO", "unit"),
    eco(4, "transport, passenger, train", "SG", "person*km"),
    eco(5, "treatment of municipal solid waste, incineration", "RoW"),
    local(6, "Public Bus", "pax-km"),
    local(7, "Incineration of other waste"),
    eco(8, "polyester fibre production, finished", "GLO"),
]


def names(cands):
    return [c.name for c in cands]


def test_tokens_drop_stop_words_and_plural_s():
    assert tokens("Market for Laptops, used") == ["laptop", "used"]
    assert "train rail" in with_synonyms("Employee Commute - MRT Only")


def test_ecoinvent_keeps_one_geography_per_name():
    index = FactorIndex(FACTORS)
    laptops = [c for c in index.eco if c.name == "market for computer, laptop"]
    assert [c.geography for c in laptops] == ["RoW"]  # SG > RoW > GLO


def test_search_finds_matches_through_synonyms():
    index = FactorIndex(FACTORS)
    assert names(index.search("Laptop", "unit"))[0] == "market for computer, laptop"
    assert "transport, passenger, train" in names(
        index.search("Employee Commute - MRT Only")
    )
    waste = names(index.search("Waste (laptop)", "kg"))
    assert "Incineration of other waste" in waste  # 本地因子单独有名额


def test_llm_queries_bring_in_factors_the_name_alone_misses():
    index = FactorIndex(FACTORS)
    assert "polyester fibre production, finished" not in names(
        index.search("Uniform", "unit")
    )
    with_query = index.search("Uniform", "unit", extra_queries=["polyester textile"])
    assert "polyester fibre production, finished" in names(with_query)


def test_local_factors_are_found_by_their_reference_product():
    """文献因子的名称是论文标题，靠 reference_product 说明它代表什么。"""
    study = Candidate(
        9, "L009", "ICE EF + Upstream (synthetic study)", "pax-km", "SG",
        "Literature / expert-derived", "transport, passenger car, petrol",
    )  # fmt: skip
    index = FactorIndex([*FACTORS, study])
    assert "ICE EF + Upstream (synthetic study)" in names(
        index.search("Business travel by car", "person*km")
    )


def test_cleaning_chemicals_point_to_cleaning_consumables():
    consumables = eco(9, "cleaning consumables, without water, in 13.6% solution state")
    index = FactorIndex([*FACTORS, consumables])
    assert consumables.name in names(index.search("Bleach", "kg"))


def test_llm_queries_lose_generic_words_unless_about_waste():
    assert clean_query("polypropylene production, per kg") == "polypropylene"
    assert (
        clean_query("waste treatment, incineration") == "waste treatment incineration"
    )


def test_llm_queries_get_their_own_share_of_the_candidates():
    """原活动名搜到很多条时，LLM 关键词带来的候选也不能被挤掉。"""
    many = [eco(100 + i, f"laptop computer variant {i}") for i in range(40)]
    index = FactorIndex([*FACTORS, *many])
    found = index.search("laptop computer", "unit", extra_queries=["polyester fibre"])
    assert "polyester fibre production, finished" in names(found)


def test_results_are_unique_and_limited():
    index = FactorIndex(FACTORS)
    found = index.search(
        "laptop display train waste bus", extra_queries=["laptop", "waste"], limit=3
    )
    assert len(found) == 3
    assert len({c.id for c in found}) == 3


@pytest.fixture
def session():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s
    engine.dispose()


def test_index_is_built_from_the_factor_library(session):
    import_factors(session, **FILES)
    session.commit()
    retrieve._cache.clear()  # 别的测试的内存数据库地址也是 sqlite://，先清掉
    index = factor_index(session)
    assert {c.source for c in index.local} == {"SEFR", "Literature / expert-derived"}
    assert all(c.source == "ecoinvent" for c in index.eco)
    assert factor_index(session) is index  # 因子库没变 → 用缓存
