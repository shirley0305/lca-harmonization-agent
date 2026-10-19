"""测试因子库导入：只用 tests/data/ 里的合成小样例（不含任何真实数据）。

样例：2 个 ecoinvent、2 个 SEFR（其中 1 个没有数值）、1 个文献因子；ecoinvent 另有 CED 和用水两个指标。
"""

from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import Base, make_engine
from app.factor_import import import_factors
from app.models import EmissionFactor, FactorImpact, FactorSource, ImpactCategory

DATA = Path(__file__).parent / "data"
FILES = {
    "factors_csv": DATA / "factors_sample.csv",
    "categories_csv": DATA / "impact_categories_sample.csv",
    "impacts_csv": DATA / "factor_impacts_sample.csv",
}


@pytest.fixture
def session():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s
    engine.dispose()


def count(session, model) -> int:
    return session.scalar(select(func.count()).select_from(model))


def value_of(session, factor_code: str, category_code: str) -> float | None:
    return session.scalar(
        select(FactorImpact.value)
        .join(EmissionFactor)
        .join(ImpactCategory)
        .where(EmissionFactor.code == factor_code, ImpactCategory.code == category_code)
    )


def test_full_import_loads_all_sources_and_values(session):
    report = import_factors(session, **FILES, sources="full")

    assert report.factors_added == 5
    names = set(session.scalars(select(FactorSource.name)))
    assert names == {"ecoinvent", "SEFR", "Literature / expert-derived"}
    # 3 个指标：gwp100 + ced_total + 用水
    assert count(session, ImpactCategory) == 3
    assert value_of(session, "E00001", "gwp100") == 0.5
    assert value_of(session, "E00001", "ced_total") == 9.5
    assert value_of(session, "L001", "gwp100") == 0.54
    # SEFR 和文献因子只有 GWP
    assert value_of(session, "S0001", "ced_total") is None


def test_missing_value_is_skipped_not_zero(session):
    import_factors(session, **FILES)
    factor = session.scalar(
        select(EmissionFactor).where(EmissionFactor.code == "S0002")
    )
    assert factor is not None  # 因子本身导入了（可以被选中）
    assert factor.impacts == []  # 但没有数值，不会被当成 0


def test_year_is_read_from_the_source_name(session):
    import_factors(session, **FILES)
    factor = session.scalar(
        select(EmissionFactor).where(EmissionFactor.code == "S0001")
    )
    assert factor.year == 2024


def test_public_import_has_no_ecoinvent(session):
    report = import_factors(session, **FILES, sources="public")

    assert report.factors_added == 3
    assert report.skipped_non_public == 2
    codes = set(session.scalars(select(EmissionFactor.code)))
    assert codes == {"S0001", "S0002", "L001"}
    assert all(session.scalars(select(FactorSource.public_ok)))
    # 公开版只有 GWP 一个指标
    assert set(session.scalars(select(ImpactCategory.code))) == {"gwp100"}


def test_rerunning_creates_no_duplicates_and_keeps_ids(session):
    import_factors(session, **FILES)
    ids_before = dict(
        session.execute(select(EmissionFactor.code, EmissionFactor.id)).all()
    )
    values_before = count(session, FactorImpact)

    report = import_factors(session, **FILES)

    assert report.factors_added == 0 and report.factors_updated == 5
    assert report.values_added == 0
    assert count(session, EmissionFactor) == 5
    assert count(session, FactorImpact) == values_before
    ids_after = dict(
        session.execute(select(EmissionFactor.code, EmissionFactor.id)).all()
    )
    assert ids_after == ids_before  # id 不变：已有的映射仍然指向同一个因子


def test_public_import_refuses_a_database_with_ecoinvent(session):
    import_factors(session, **FILES, sources="full")
    with pytest.raises(RuntimeError, match="fresh database"):
        import_factors(session, **FILES, sources="public")


def test_unknown_sources_value_is_rejected(session):
    with pytest.raises(ValueError):
        import_factors(session, **FILES, sources="everything")


def test_literature_reference_products_fill_only_empty_ones(session):
    """文献因子的名称常是论文标题，导入时可以从另一份 CSV 补上 reference_product（检索要用）；已有的不覆盖。"""
    import_factors(
        session,
        **FILES,
        reference_products_csv=DATA / "literature_reference_products_sample.csv",
    )
    products = dict(
        session.execute(
            select(EmissionFactor.code, EmissionFactor.reference_product)
        ).all()
    )
    assert products["L001"] == "electricity, grid (synthetic)"
    assert products["E00001"] == "electricity (synthetic)"
    assert products["S0001"] is None
