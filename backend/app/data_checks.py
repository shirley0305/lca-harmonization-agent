"""自动发现数据问题（FR-16）：一组“体检规则”，每条只查一种问题，查到就挂到那条活动上并写明原因。

两类检查：
- 读文件时才看得到的（app/matrix_extract.py、app/report_extract.py 的 issues）：导入时存进 quality_flag
    sign                输入 / 输出的符号写反（矩阵的阶段列、flow 自己的 I/O 列；计算表的负数）
    draft_row           名字以括号开头，像专家的草稿备注
    estimated_quantity  Word 报告里写成范围或上限，取了中间值 / 上限
    broken_formula      计算表里这个数量的公式坏了（如 #REF!），只能用 Excel 上次存的值（第 6 项）
- 随时现算的（这里）：每次打开都按当前数据算，研究员改了单位、换了因子，提示跟着变
    unknown_unit        单位空着，或认不出
    name_unit           活动名和单位对不上：名字是用电，单位却不是能量；名字是用水，单位却不是体积 / 质量
    duplicate           同一个过程里，同名同单位的活动出现不止一次
    factor_kind         能量数量（kWh、MJ…）配了不是能源的因子——疑似行错位

规则都用 11/2 的真实数据核对过（Project 文档 08）：21 个 Matrix 里文档 10 记过的 8 条符号问题全部找出、
另外多找出 5 条；用电 / 用水规则在 362 个评估活动里只标出 3 条，都是真问题（包括那条已知的行错位）。
没做的：计算表 “Total 和各行之和对不上”——Total 上面是换算步骤不是零件，94 个块里 49 个本来就不相等，
合计是否正确由端到端核对（NFR-15）检查；“数量超出范围”——合同规模不同，要按功能单位比，暂不做。

研究员确认没问题的（dismiss）记在 quality_flag 里（resolved = True，写审计日志），以后不再提示；
修好了的（比如改了单位）现算的检查自然就不再报。
"""

import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Activity, EfMapping, EmissionFactor, QualityFlag
from app.units import standardize

# 类型 → 页面上的短标题
CHECKS: dict[str, str] = {
    "sign": "Sign reversed in the file",
    "draft_row": "Looks like a draft note",
    "estimated_quantity": "Quantity estimated from a range",
    "broken_formula": "Formula broken in the file",
    "unknown_unit": "Unit missing or not recognised",
    "name_unit": "Name and unit do not match",
    "duplicate": "Listed twice in the same process",
    "factor_kind": "Energy amount with a non-energy factor",
}
STORED = {
    "sign",
    "draft_row",
    "estimated_quantity",
    "broken_formula",
}  # 导入时存的；其余现算

ENERGY_UNITS = {"kWh", "MJ"}  # 标准单位（app/units.py 已把 Wh、MWh、kJ… 换成这两个）
WATER_UNITS = {"m3", "l", "kg", "metric ton"}
ELECTRICITY = re.compile(r"\belectricity\b", re.IGNORECASE)
WATER = re.compile(r"\bwater\b", re.IGNORECASE)
# 名字里有 water 但不是“用水”的：饮水机、热水器、水枪……
NOT_WATER_USE = re.compile(
    r"\b(bottle|dispenser|heater|jet|proof|pump|filter|cooler)", re.IGNORECASE
)


@dataclass
class Finding:
    activity_id: int
    type: str
    message: str
    dismissed: bool = False


def _live(activity: Activity, factor: EmissionFactor | None) -> list[Finding]:
    """一条活动的现算检查。"""
    out: list[Finding] = []
    # 10/16 加单位标准化之前导入的活动没存 std_unit：当场按原单位换算，不能当成“认不出”
    name = activity.raw_name
    unit = activity.std_unit or standardize(1.0, activity.unit)[1]
    if not activity.unit or unit is None:
        shown = f"'{activity.unit}'" if activity.unit else "empty"
        out.append(
            Finding(
                activity.id,
                "unknown_unit",
                f"The unit is {shown}; check it in the file.",
            )
        )
    if ELECTRICITY.search(name) and unit is not None and unit not in ENERGY_UNITS:
        out.append(
            Finding(
                activity.id,
                "name_unit",
                f"An electricity activity measured in '{activity.unit}'; electricity is "
                "usually in kWh. The row may be shifted.",
            )
        )
    elif (
        WATER.search(name)
        and not NOT_WATER_USE.search(name)
        and unit is not None
        and unit not in WATER_UNITS
    ):
        out.append(
            Finding(
                activity.id,
                "name_unit",
                f"A water activity measured in '{activity.unit}'; water is usually in m3, "
                "litres or kg.",
            )
        )
    # 因子的单位也先标准化（电池的文献因子按 Wh 给值：Wh 和 kWh 是同一种量，不算错）
    factor_unit = standardize(1.0, factor.unit)[1] if factor is not None else None
    if factor is not None and unit in ENERGY_UNITS and factor_unit not in ENERGY_UNITS:
        out.append(
            Finding(
                activity.id,
                "factor_kind",
                f"An amount of energy ({activity.unit}) is matched to '{factor.name}', "
                f"which is per {factor.unit}. The row may be shifted, or the factor is wrong.",
            )
        )
    return out


def _duplicates(activities: list[Activity]) -> list[Finding]:
    groups: dict[tuple, list[Activity]] = {}
    for a in activities:
        key = (a.process_id, a.raw_name.strip().lower(), a.std_unit or a.unit)
        groups.setdefault(key, []).append(a)
    out = []
    for same in groups.values():
        if len(same) < 2:
            continue
        rows = ", ".join(str(a.source_row) for a in same if a.source_row)
        for a in same:
            out.append(
                Finding(
                    a.id,
                    "duplicate",
                    f"'{a.raw_name}' appears {len(same)} times in this process"
                    + (f" (rows {rows})" if rows else "")
                    + "; check that it is not counted twice.",
                )
            )
    return out


def find_issues(session: Session, datapoint_id: int) -> list[Finding]:
    """这个 datapoint 的全部数据问题：存下的（导入时）+ 现算的；研究员确认过的标 dismissed。"""
    activities = list(
        session.scalars(
            select(Activity)
            .where(Activity.datapoint_id == datapoint_id)
            .order_by(Activity.id)
        )
    )
    ids = [a.id for a in activities]
    factors = dict(
        session.execute(
            select(EfMapping.activity_id, EmissionFactor)
            .join(EmissionFactor, EfMapping.chosen_factor_id == EmissionFactor.id)
            .where(EfMapping.activity_id.in_(ids))
        ).all()
    )
    flags = list(
        session.scalars(
            select(QualityFlag).where(
                QualityFlag.activity_id.in_(ids), QualityFlag.type.in_(CHECKS)
            )
        )
    )
    dismissed = {(f.activity_id, f.type) for f in flags if f.resolved}

    findings = [
        Finding(f.activity_id, f.type, f.message)
        for f in flags
        if f.type in STORED and not f.resolved
    ]
    for a in activities:
        findings += _live(a, factors.get(a.id))
    findings += _duplicates(activities)
    for f in findings:
        f.dismissed = (f.activity_id, f.type) in dismissed
    # 已确认的存下来的问题也列出来（标 dismissed），研究员能看到并撤销
    findings += [
        Finding(f.activity_id, f.type, f.message, dismissed=True)
        for f in flags
        if f.type in STORED and f.resolved
    ]
    order = {a.id: n for n, a in enumerate(activities)}
    findings.sort(key=lambda f: (f.dismissed, order[f.activity_id], f.type))
    return findings
