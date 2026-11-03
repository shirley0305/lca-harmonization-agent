"""GHG scope（11/3 新增，FR-35）：每条活动属于 GHG Protocol 的 Scope 1 / 2 / 3（Scope 3 再分 15 个类别）。

为什么需要：公司碳报告（GHG Protocol、SGX 披露）按 scope 拆：Scope 1 = 自己直接排（自有车辆、发电机的燃料，
制冷剂泄漏），Scope 2 = 外购的电，Scope 3 = 上下游（采购、员工通勤、废物、出差…）。ADVISE 的
Classification 页也给每条活动标 Scope。和系统里已有的 “scope”（Office / Service related / Employee Commute，
见 app/agent/classify.py）是两回事，所以这里一律叫 GHG scope。

做法：确定性规则 + 一句理由（和 DQR 一样不用 LLM：看类别、名字和单位就能判断，规则可审核、不花 token）。
研究员可以改，只存改过的（activity.ghg_scope，如 "1"、"2"、"3.7"），其余每次按规则现算。

规则（11/3 用 1,447 条专家分类过的真实活动核对过，见 README）：
- 电 → Scope 2（外购电力）
- 名字写明制冷剂泄漏 → Scope 1；固定燃烧 / 发电机 / 自有车辆的燃料 → Scope 1
- 员工通勤 → Scope 3 · 7；运废物去处理厂 → Scope 3 · 5（GHG Protocol 第 5 类包括第三方运输废物）；
  车辆的隐含排放（按 kg 算的车辆制造）→ Scope 3 · 2；名字写明公司自有车辆 / 公司货车 / 巡逻车 → Scope 1
- 其他运输（拜访客户、运设备…）：数据里没写车是不是公司的——自有就是 Scope 1，外包是 Scope 3。
  按人·公里算的先归 Scope 3 · 6（出差），按吨·公里的归 Scope 3 · 4（上游运输），**标为拿不准**，请研究员确认
- 废物 → Scope 3 · 5；材料和设备、用水 → Scope 3 · 1（耐用设备有的公司报在第 2 类 Capital goods，理由里写明，可改）
- 还没分类的活动没有 GHG scope
"""

import re
from dataclasses import dataclass

# GHG Protocol Scope 3 的 15 个类别（下拉框用全部；本平台的服务类数据主要是 1、2、4、5、6、7）
SCOPE3_CATEGORIES = {
    1: "Purchased goods and services",
    2: "Capital goods",
    3: "Fuel- and energy-related activities",
    4: "Upstream transportation and distribution",
    5: "Waste generated in operations",
    6: "Business travel",
    7: "Employee commuting",
    8: "Upstream leased assets",
    9: "Downstream transportation and distribution",
    10: "Processing of sold products",
    11: "Use of sold products",
    12: "End-of-life treatment of sold products",
    13: "Downstream leased assets",
    14: "Franchises",
    15: "Investments",
}
SCOPE_NAMES = {1: "Direct emissions", 2: "Purchased electricity"}
CODES = ("1", "2", *(f"3.{n}" for n in SCOPE3_CATEGORIES))


@dataclass(frozen=True)
class GhgScope:
    code: str  # "1"、"2"、"3.7"
    reason: str
    sure: bool = True  # False = 规则拿不准（自有还是外包），请研究员确认
    by: str = "rule"  # rule / researcher

    @property
    def scope(self) -> int:
        return int(self.code.split(".")[0])

    @property
    def category(self) -> int | None:
        return int(self.code.split(".")[1]) if "." in self.code else None


def label(code: str) -> str:
    """ "3.7" → "Scope 3 · 7 Employee commuting"；"2" → "Scope 2 · Purchased electricity"。"""
    if "." in code:
        n = int(code.split(".")[1])
        return f"Scope 3 · {n} {SCOPE3_CATEGORIES[n]}"
    return f"Scope {code} · {SCOPE_NAMES[int(code)]}"


def _has(text: str, *words: str) -> bool:
    return any(re.search(w, text, re.IGNORECASE) for w in words)


def suggest(name: str, category: str | None, unit: str | None) -> GhgScope | None:
    """规则建议；还没分类时返回 None。"""
    if not category:
        return None
    tier1 = category.split(" (")[0]
    unit = (unit or "").lower()

    if tier1 == "Electricity":
        return GhgScope("2", "Purchased electricity.")
    if _has(name, r"refrigerant (leak|loss|top.?up)", r"fugitive"):
        return GhgScope("1", "Refrigerant leaking from the company's own equipment.")
    if _has(name, r"stationary combustion", r"generator", r"mobile combustion"):
        return GhgScope("1", "Fuel burnt in the company's own equipment or vehicles.")

    if tier1 == "Transport":
        if "commute" in category.lower() or _has(name, r"commut"):
            return GhgScope("3.7", "Employees travelling between home and work.")
        if _has(name, r"waste"):
            return GhgScope(
                "3.5", "Transport of waste to treatment, usually by a third party."
            )
        if _has(name, r"embodied") or unit == "kg":
            return GhgScope(
                "3.2", "Making the vehicle (embodied emissions), a capital good."
            )
        if _has(name, r"company.?owned", r"company van", r"own vehicle", r"patrol"):
            return GhgScope("1", "Fuel used by the company's own vehicle.")
        if "person" in unit:
            return GhgScope(
                "3.6",
                "Business travel; if the company owns the vehicle, change to Scope 1.",
                sure=False,
            )
        return GhgScope(
            "3.4",
            "Goods transported by others; if the company owns the vehicle, change to Scope 1.",
            sure=False,
        )
    if tier1 == "Waste":
        return GhgScope("3.5", "Waste from the company's operations.")
    if tier1 == "Materials and equipment":
        return GhgScope(
            "3.1",
            "Purchased goods and services (durable equipment can be reported as 3.2 Capital goods).",
        )
    return GhgScope(
        "3.1", "Not one of the known categories; check the scope.", sure=False
    )


def ghg_scope(
    name: str, category: str | None, unit: str | None, override: str | None
) -> GhgScope | None:
    """最终的 GHG scope：研究员改过的用研究员的，否则用规则建议。"""
    rule = suggest(name, category, unit)
    if override in CODES:
        return GhgScope(
            override,
            rule.reason if rule else "Set by the researcher.",
            True,
            "researcher",
        )
    return rule
