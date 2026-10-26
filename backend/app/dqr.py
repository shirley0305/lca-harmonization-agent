"""数据质量评分（S1，FR-17，UC-07）：每条活动在 5 个 DQR 维度上的建议分 + 理由，研究员可以改。

为什么需要：同样 100 kg CO2，有的是电表读数、有的是问卷估算；有的因子是新加坡的、有的是全球平均。
DQR 让读报告的人知道每个数有多可信：每个维度 1（最好）– 5（最差），定义照专家 Matrix 的 DQR 表（PACT）。

做法（10/26，Claude 决定）：
- **规则建议，确定性代码**：每个维度一条规则 + 一句理由（英文，页面和导出直接显示）。规则来自 DQR 表的定义，
  并对照了专家在 3 个专业服务 Matrix 里的逐条打分（地域、技术的规律最明显）；不为个别特例加规则
- **只存研究员改过的分**（activity.dqr，JSON：维度 → {score, reason}）；没改的维度每次按规则现算，
  换了因子建议分自动跟着变（和 LCIA 结果“现算不存”同一个思路）
- 整份研究的 DQR = 按每条 flow 对所选指标的贡献（绝对值）加权平均——专家 Matrix 第 39 行就是这么算的；
  没有分的 flow 不参与，单独报告条数

规则（因子 = 研究员接受的那个；还没选因子时，看因子的 3 个维度没有分）：
- Geographical（因子的地区 vs 研究的国家）：同一国家或它的下级地区 1；其他国家 / 区域（RER、RoW 等）3；
  全球平均 GLO 4；不知道 5。Goal & Scope 没写地域时按新加坡（本平台的默认场景），理由里写明
- Temporal（因子年份 vs 研究年份）：相差 ≤1 年 1、≤2 年 2、≤3 年 3、≤4 年 4、更久 5；ecoinvent 按版本发布年
  （3.11 → 2024）；文献 / 专家推导因子没有年份时 1（它们是专家为同一批研究整理的，和专家的打分一致）；
  其他没有年份的因子 3（要研究员核对）；研究年份取 Goal & Scope 时间段里最大的年份，没写时取去年
- Technological（因子代表的技术）：按金额算的因子（单位是货币）4；SEFR / 文献（本地同类活动的数据）2；
  ecoinvent（通用数据库的同类技术平均）3
- Completeness：默认 2（清单按系统边界收集，有已知缺口时研究员改）
- Reliability（活动数据怎么来的）：员工通勤类、按距离计的运输（单位含 km，距离多是估的）4；
  问卷式计算表导入的 3（按假设换算）；其他 2（公司提供的记录，没有独立核实）
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime

from app.lcia import LciaResult
from app.models import Activity, Datapoint, EmissionFactor, SourceKind

DIMENSIONS = (
    "technological",
    "temporal",
    "geographical",
    "completeness",
    "reliability",
)
CURRENCIES = {"usd", "sgd", "eur", "gbp", "cny", "rmb", "jpy", "aud", "myr", "inr"}
# ecoinvent 版本 → 发布年（因子表里 ecoinvent 没有年份）
ECOINVENT_YEARS = {"3.9": 2022, "3.10": 2023, "3.11": 2024, "3.12": 2025}
DEFAULT_COUNTRY = "SG"
COUNTRY_NAMES = {"singapore": "SG"}


@dataclass
class Rating:
    score: int | None  # 1–5；没法打分时为 None（理由里说明）
    reason: str
    by: str = "rule"  # "rule" = 规则建议；"researcher" = 研究员改过
    # 研究员改过的维度：规则原本建议的分和理由（页面上显示，可以一键回到建议）
    suggested_score: int | None = None
    suggested_reason: str | None = None


def study_country(dp: Datapoint) -> tuple[str, bool]:
    """研究的国家代码；第二个值 = 是否用了默认值（Goal & Scope 没写地域）。"""
    text = (dp.geography or "").strip()
    if not text:
        return DEFAULT_COUNTRY, True
    if re.fullmatch(r"[A-Za-z]{2}", text):
        return text.upper(), False
    return COUNTRY_NAMES.get(text.lower(), text), False


def study_year(dp: Datapoint) -> tuple[int, bool]:
    """研究年份 = 时间段里最大的 4 位年份；第二个值 = 是否用了默认值（去年）。"""
    years = [
        int(y) for y in re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", dp.time_period or "")
    ]
    if years:
        return max(years), False
    return datetime.now(UTC).year - 1, True


def factor_year(factor: EmissionFactor) -> int | None:
    if factor.year:
        return factor.year
    if factor.source.name.lower().startswith("ecoinvent"):
        m = re.match(r"(\d+\.\d+)", factor.source.version or "")
        return ECOINVENT_YEARS.get(m.group(1)) if m else None
    return None


def _geographical(factor: EmissionFactor, dp: Datapoint) -> Rating:
    country, assumed = study_country(dp)
    note = " (study geography not set; assumed Singapore)" if assumed else ""
    geo = (factor.geography or "").strip()
    if not geo:
        return Rating(5, "The factor's geography is unknown.")
    if geo.upper() == country.upper() or geo.upper().startswith(country.upper() + "-"):
        return Rating(1, f"Factor is specific to {geo}, the study's country{note}.")
    if geo.upper() == "GLO":
        return Rating(4, "Factor is a global average (GLO).")
    if re.fullmatch(r"[A-Z]{2}(-[A-Z0-9]+)?", geo):
        return Rating(
            3, f"Factor is for another country ({geo}), used as a proxy{note}."
        )
    return Rating(
        3, f"Factor is a regional average ({geo}), not the study's country{note}."
    )


def _temporal(factor: EmissionFactor, dp: Datapoint) -> Rating:
    year, assumed = study_year(dp)
    ref = f"{year} (study period not set; assumed last year)" if assumed else str(year)
    fy = factor_year(factor)
    if fy is None and factor.source.name.lower().startswith("literature"):
        return Rating(
            1, "Expert-derived factor compiled for these studies; year not recorded."
        )
    if fy is None:
        return Rating(3, "The factor's year is not recorded; check its source.")
    gap = max(year - fy, 0)
    score = (
        1 if gap <= 1 else 2 if gap <= 2 else 3 if gap <= 3 else 4 if gap <= 4 else 5
    )
    return Rating(score, f"Factor year {fy}, study year {ref}: {gap} year(s) apart.")


def _technological(factor: EmissionFactor) -> Rating:
    if factor.unit.strip().lower() in CURRENCIES:
        return Rating(
            4,
            f"Spend-based factor (per {factor.unit}): a price proxy, not the technology.",
        )
    source = factor.source.name
    if source.lower().startswith("ecoinvent"):
        return Rating(
            3, "Generic database average for an equivalent technology (ecoinvent)."
        )
    return Rating(2, f"Local dataset for the same kind of activity ({source}).")


def _reliability(activity: Activity, kind: SourceKind | None) -> Rating:
    if activity.category and "commute" in activity.category.lower():
        return Rating(4, "Commuting data is usually estimated from a staff survey.")
    unit = (activity.std_unit or activity.unit or "").lower()
    if "km" in unit:
        return Rating(
            4, f"Distance-based transport ({unit}): distances are usually estimated."
        )
    if kind == SourceKind.QUESTIONNAIRE:
        return Rating(
            3, "Derived from questionnaire answers with conversion assumptions."
        )
    return Rating(
        2, "Company-provided records, calculated but not independently verified."
    )


def suggest(
    activity: Activity,
    factor: EmissionFactor | None,
    dp: Datapoint,
    kind: SourceKind | None,
) -> dict[str, Rating]:
    """规则建议（不看研究员改过的分）。"""
    no_factor = Rating(None, "No factor chosen yet; rated once a factor is approved.")
    return {
        "technological": _technological(factor) if factor else no_factor,
        "temporal": _temporal(factor, dp) if factor else no_factor,
        "geographical": _geographical(factor, dp) if factor else no_factor,
        "completeness": Rating(
            2,
            "Default: the inventory follows the study's system boundary; lower it if there are known gaps.",
        ),
        "reliability": _reliability(activity, kind),
    }


def ratings(
    activity: Activity,
    factor: EmissionFactor | None,
    dp: Datapoint,
    kind: SourceKind | None,
) -> dict[str, Rating]:
    """最终的分：研究员改过的维度用研究员的，其余用规则建议。"""
    out = suggest(activity, factor, dp, kind)
    for dim, value in (activity.dqr or {}).items():
        if dim in out and value:
            rule = out[dim]
            out[dim] = Rating(
                value["score"],
                value.get("reason") or "",
                "researcher",
                rule.score,
                rule.reason,
            )
    return out


@dataclass
class DimensionSummary:
    score: float | None  # 加权平均；没有能参与的 flow 时为 None
    flows: int  # 参与加权的 flow 条数


def summarise(
    result: LciaResult, code: str, by_activity: dict[int, dict[str, Rating]]
) -> dict[str, DimensionSummary]:
    """整份研究的 DQR：按每条 flow 对指标 code 的影响（绝对值）加权平均。"""
    out = {}
    for dim in DIMENSIONS:
        total_w = weighted = 0.0
        n = 0
        for f in result.flows:
            impact = f.impacts.get(code)
            r = by_activity.get(f.activity.id, {}).get(dim)
            if impact is None or r is None or r.score is None:
                continue
            w = abs(impact)
            total_w += w
            weighted += w * r.score
            n += 1
        out[dim] = DimensionSummary(weighted / total_w if total_w else None, n)
    return out
