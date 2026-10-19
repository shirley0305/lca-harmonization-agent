"""测试单位标准化（#7）：写法统一成因子库的写法，只换算量级，认不出的不猜。"""

import pytest

from app.units import (
    DEFINITIONS,
    STANDARD_UNITS,
    definition_factor,
    standardize,
    standardize_unit,
)


@pytest.mark.parametrize(
    ("unit", "std"),
    [
        ("kwh", "kWh"),  # 大小写
        ("KWH ", "kWh"),  # 首尾空格
        ("pax-km", "person*km"),  # 同义词
        ("person * km", "person*km"),  # * 两边的空格
        ("metric ton*km", "metric ton*km"),
        ("tkm", "metric ton*km"),
        ("Unit", "unit"),
        ("piece", "unit"),
        ("h", "hour"),
        ("usd", "USD"),
        ("scans", "scan"),
        ("Litre", "l"),
    ],
)
def test_spellings_become_the_factor_library_spelling(unit, std):
    assert standardize_unit(unit).unit == std


def test_every_standard_unit_maps_to_itself():
    for unit in STANDARD_UNITS:
        assert standardize(2.5, unit) == (2.5, unit)


@pytest.mark.parametrize(
    ("quantity", "unit", "expected"),
    [
        (500, "Wh", (0.5, "kWh")),
        (2, "MWh", (2000, "kWh")),
        (250, "g", (0.25, "kg")),
        (3, "GJ", (3000, "MJ")),
        (1.5, "MJ", (1.5, "MJ")),  # 不跨量纲：MJ 不转 kWh
        (2, "tonne", (2, "metric ton")),  # kg 和 metric ton 都是因子库写法，不互转
    ],
)
def test_only_the_scale_is_converted(quantity, unit, expected):
    q, u = standardize(quantity, unit)
    assert u == expected[1]
    assert q == pytest.approx(expected[0])


@pytest.mark.parametrize("unit", ["", None, "   ", "bananas", "#REF!"])
def test_unknown_units_are_not_guessed(unit):
    assert standardize_unit(unit) is None
    assert standardize(3, unit) == (None, None)


def test_conversions_by_definition_work_both_ways_and_never_cross_quantities():
    assert definition_factor("kWh", "MJ") == 3.6
    assert definition_factor("MJ", "kWh") == pytest.approx(1 / 3.6)
    assert definition_factor("kg", "metric ton") == pytest.approx(0.001)
    assert definition_factor("l", "MJ") is None  # 要热值，不是定义
    assert definition_factor("m3", "kg") is None  # 要密度


def test_definition_factor_handles_factor_units_at_another_scale():
    # 活动导入时 Wh → kWh，但有的文献因子按 Wh 给值（10/19 端到端核对发现）
    assert definition_factor("kWh", "Wh") == pytest.approx(1000)
    assert definition_factor("Wh", "kWh") == pytest.approx(0.001)
    assert definition_factor("kg", "g") == pytest.approx(1000)
    assert definition_factor("MWh", "MJ") == pytest.approx(
        3600
    )  # 先到 kWh，再按定义到 MJ
    assert definition_factor("Wh", "kg") is None  # 不同的量，仍然不能猜
    assert definition_factor(None, "kg") is None
    # 只用标准写法（活动单位先标准化，再和因子单位比）
    assert all(a in STANDARD_UNITS and b in STANDARD_UNITS for a, b in DEFINITIONS)


def test_calculation_sheet_spellings_are_recognised():
    # 问卷式计算表（#10）的写法：和 Matrix 不完全一样
    assert standardize(2, "metric ton-km ") == (2, "metric ton*km")
    assert standardize(5, "pieces of gloves") == (5, "piece of glove")
    assert standardize(3, "pieces of mask") == (3, "piece of mask")
    assert standardize(1, "Bottles") == (None, None)  # 物品计数不猜，留给研究员
