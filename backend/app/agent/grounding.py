"""回答里的数字有没有出处（12/14）：问答回答完以后用代码核对，不靠模型自觉。

为什么：prompt 里写了“数字只能来自工具”，但模型偶尔还是会自己做减法（评估抓到过 41,700 = 554,100 − 512,400），
或者把前一轮的数凭印象再说一遍。研究员会直接拿这些数写报告，所以每个数都要能在这次查到的工具结果里找到。

规则（和 scripts/evaluate_ask.py 共用，评估和线上同一标准）：
- 同一个数，允许四舍五入（差 1% 以内）
- 百分比 ↔ 比例（61.3 ↔ 0.613），kg ↔ t（512.4 t ↔ 512,400 kg）
- 不查：小整数（≤ 20：条数、Scope 1、Top 3）和年份；问题里自己说的数（“95% range”）
- 前几轮回答里的数不算出处：可能已经过时（研究员刚审核过），要重新查
"""

import re

NUMBER = re.compile(r"(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?(?![\w])")


def numbers(text: str) -> list[float]:
    """文字里的数：1,234.5 → 1234.5；字母旁边的不算（CO2、GWP100、C04、Scope3）；Unicode 减号当负号。"""
    out = []
    for m in NUMBER.finditer(str(text).replace("−", "-")):
        try:
            out.append(float(m.group().replace(",", "")))
        except ValueError:
            continue
    return out


def close(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.01 * abs(b), 0.051)


def grounded_in(n: float, sources: list[float]) -> bool:
    """n 能不能在 sources 里找到：同一个数、百分比 ↔ 比例、kg ↔ t。"""
    return any(
        close(n, m) or close(n, m * 100) or close(n * 100, m) or close(n * 1000, m)
        for m in sources
    )


def checked(n: float) -> bool:
    """要查出处的数：小整数（条数、Scope 1、Top 3）和年份不查。"""
    return not (n == int(n) and (abs(n) <= 20 or 1900 <= n <= 2100))


def ungrounded(answer: str, sources: str, question: str = "") -> list[float]:
    """回答里找不到出处的数（按出现顺序、去重）。"""
    pool = numbers(sources) + numbers(question)
    out: list[float] = []
    for n in numbers(answer):
        if checked(n) and not grounded_in(n, pool) and n not in out:
            out.append(n)
    return out
