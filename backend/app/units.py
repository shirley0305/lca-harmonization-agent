"""单位标准化（#7）：把文件里五花八门的单位写法统一成因子库里的写法。

为什么：专家 Matrix 里同一个单位有多种写法（kWh / kwh、pax-km / person*km、piece / unit），
以后匹配因子、换算单位时要逐字比较，写法不统一就会对不上。

规则（确定性代码，不用 LLM）：
- 标准写法 = 因子库（ecoinvent / SEFR / 文献）里用的写法，例如 kWh、metric ton*km、person*km、hour
- 只换算“量级”：Wh → kWh（× 0.001）、g → kg（× 0.001）、MWh → kWh（× 1000）；
  导入时不跨量纲（kWh 不转 MJ）——要看匹配到的因子用什么单位，见本文件末尾的“活动单位 → 因子单位”（#9）
- 认不出的单位：原样保留，标准单位为空，由调用方给警告；绝不猜
- 金额（USD、SGD）和次数（scan）也是合法单位：文献里有按金额、按次数的因子
"""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class StdUnit:
    unit: str  # 标准写法
    factor: float = 1.0  # 原数量 × factor = 标准数量


# 因子库里出现过的写法（10/16 统计 factors.csv：ecoinvent、SEFR、文献），本身就是标准写法
STANDARD_UNITS = (
    "kg",
    "kWh",
    "unit",
    "m3",
    "MJ",
    "ha",
    "metric ton*km",
    "m2",
    "hour",
    "km",
    "m",
    "metric ton",
    "person*km",
    "l",
    "m*year",
    "m2*year",
    "km*year",
    "guest night",
    "kg*day",
    "kW",
    "man-day",
    "m2*man-day",
    "m2*a",
    "USD",
    "SGD",
    "scan",
    "piece of mask",  # 专家的文献因子（口罩、手套按只计）
    "piece of glove",
)

# 其他写法 → 标准写法（键不分大小写，见 _key）
_ALIASES: dict[str, StdUnit] = {
    # 质量
    "g": StdUnit("kg", 0.001),
    "kilogram": StdUnit("kg"),
    "kgs": StdUnit("kg"),
    "t": StdUnit("metric ton"),
    "tonne": StdUnit("metric ton"),
    "tonnes": StdUnit("metric ton"),
    "ton": StdUnit("metric ton"),
    # 能量
    "wh": StdUnit("kWh", 0.001),
    "mwh": StdUnit("kWh", 1000),
    "gj": StdUnit("MJ", 1000),
    # 体积
    "litre": StdUnit("l"),
    "liter": StdUnit("l"),
    "litres": StdUnit("l"),
    "liters": StdUnit("l"),
    "ml": StdUnit("l", 0.001),
    "m^3": StdUnit("m3"),
    "m³": StdUnit("m3"),
    "cbm": StdUnit("m3"),
    # 运输
    "pax-km": StdUnit("person*km"),
    "pax*km": StdUnit("person*km"),
    "pkm": StdUnit("person*km"),
    "person-km": StdUnit("person*km"),
    "passenger*km": StdUnit("person*km"),
    "passenger-km": StdUnit("person*km"),
    "tkm": StdUnit("metric ton*km"),
    "t*km": StdUnit("metric ton*km"),
    "t-km": StdUnit("metric ton*km"),
    "tonne*km": StdUnit("metric ton*km"),
    "tonne-km": StdUnit("metric ton*km"),
    "ton*km": StdUnit("metric ton*km"),
    "metric ton-km": StdUnit("metric ton*km"),  # 计算表的写法（#10）
    # 时间
    "h": StdUnit("hour"),
    "hr": StdUnit("hour"),
    "hrs": StdUnit("hour"),
    "hours": StdUnit("hour"),
    # 个数
    "units": StdUnit("unit"),
    "piece": StdUnit("unit"),
    "pieces": StdUnit("unit"),
    "pc": StdUnit("unit"),
    "pcs": StdUnit("unit"),
    "item": StdUnit("unit"),
    "items": StdUnit("unit"),
    "no.": StdUnit("unit"),
    "nos": StdUnit("unit"),
    "scans": StdUnit("scan"),
    "pieces of mask": StdUnit("piece of mask"),
    "pieces of masks": StdUnit("piece of mask"),
    "pieces of glove": StdUnit("piece of glove"),
    "pieces of gloves": StdUnit("piece of glove"),
    # 面积
    "m^2": StdUnit("m2"),
    "m²": StdUnit("m2"),
}


def _key(unit: str) -> str:
    """归一化写法：小写、去掉首尾和 * 两边的空格、连续空格变一个。"""
    text = unit.strip().lower().replace("·", "*").replace("×", "*")
    text = re.sub(r"\s*\*\s*", "*", text)
    return re.sub(r"\s+", " ", text)


_LOOKUP: dict[str, StdUnit] = {_key(u): StdUnit(u) for u in STANDARD_UNITS}
_LOOKUP.update({_key(k): v for k, v in _ALIASES.items()})


def standardize_unit(unit: str | None) -> StdUnit | None:
    """单位 → 标准写法和换算系数；认不出（或为空）返回 None。"""
    if not unit or not unit.strip():
        return None
    return _LOOKUP.get(_key(unit))


def standardize(
    quantity: float | None, unit: str | None
) -> tuple[float | None, str | None]:
    """(数量, 单位) → (标准数量, 标准单位)；认不出的单位返回 (None, None)。"""
    std = standardize_unit(unit)
    if std is None:
        return None, None
    return (quantity * std.factor if quantity is not None else None), std.unit


# ---------- 活动单位 → 因子单位（#9，FR-07）----------
#
# 活动的单位和选中的因子不同时，要先把数量换算成因子的单位才能相乘。分两种：
# - 同一种量、只是单位不同（kWh 和 MJ 都是能量）：换算系数是单位的定义，不用任何假设，这里自动换算
# - 不同的量（升柴油 → MJ 要密度和热值；m3 水 → kg 要密度；person*km → km 要载客率）：
#   系数取决于具体物质或假设，不能猜，由研究员填写系数和来源（存进 unit_conversion 表）

# (从, 到) → 1 个“从”等于多少个“到”。反方向自动取倒数
DEFINITIONS: dict[tuple[str, str], float] = {
    ("kWh", "MJ"): 3.6,
    ("metric ton", "kg"): 1000,
    ("m3", "l"): 1000,
    ("km", "m"): 1000,
    ("ha", "m2"): 10000,
}


def _defined(from_unit: str, to_unit: str) -> float | None:
    if (from_unit, to_unit) in DEFINITIONS:
        return DEFINITIONS[(from_unit, to_unit)]
    if (to_unit, from_unit) in DEFINITIONS:
        return 1 / DEFINITIONS[(to_unit, from_unit)]
    return None


def definition_factor(from_unit: str | None, to_unit: str) -> float | None:
    """两个单位之间按定义的换算系数（1 from = ? to）；不是同一种量、或没收录，返回 None。

    因子的单位不一定是标准写法（有的文献因子按 Wh、g 给值）：两边都先换成标准单位
    （1 Wh = 0.001 kWh），所以 kWh → Wh = 1000 也能自动算（10/19 端到端核对发现）。
    """
    if from_unit is None:
        return None
    direct = _defined(from_unit, to_unit)
    if direct is not None:
        return direct
    a, b = standardize_unit(from_unit), standardize_unit(to_unit)
    if a is None or b is None:
        return None
    # 1 from = a.factor 个 a.unit；1 to = b.factor 个 b.unit
    between = 1.0 if a.unit == b.unit else _defined(a.unit, b.unit)
    return None if between is None else a.factor * between / b.factor


def definition_source(from_unit: str, to_unit: str, factor: float) -> str:
    return f"Unit definition: 1 {from_unit} = {factor:g} {to_unit}"
