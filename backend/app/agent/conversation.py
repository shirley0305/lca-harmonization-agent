"""问答对话的上下文工程（12/25）：最近几轮原样带给模型，更早的压缩成一段摘要。

为什么：对话越长，每次都把全部历史发给模型，token 越来越多，模型也更容易被很早的内容带偏；
原来的做法是只带最近 10 轮、超过就丢掉（丢掉的内容模型就不知道了）。现在：
- 最近 KEEP 轮：问题和回答原文（追问“那第二大的呢”要靠它）
- 更早的：一段不超过约 120 词的摘要——问过什么、涉及哪些活动 / 阶段 / 指标、得出了什么结论、还有什么没解决
- 摘要里不放数字：数字每次都用工具重新查（研究数据可能已经变了；回答里的数字也要能在这次的工具结果里找到）

摘要只在有新的“更早的轮次”时才更新一次（一次 LLM 调用，complete_json），写回 ask_conversation。
"""

import re

from app.agent.llm import LLMClient

KEEP = 4  # 最近几轮原样带
SUMMARY_WORDS = 120

SUMMARY_PROMPT = f"""You keep a short memory of a researcher's conversation with the study assistant of an LCA platform.
Update the summary so far with the new turns. Keep what the researcher asked about, which activities, stages or impact
categories came up, conclusions reached and anything left open. Leave out every number (amounts, shares, counts, ranges):
numbers are looked up again from the study when needed. Write plain sentences, at most {SUMMARY_WORDS} words.
Return JSON: {{"summary": "..."}}"""

# 双保险：模型还是写了数字时去掉（两位以上的数、带小数或百分号的数）；“Scope 3”“GWP100”这种挨着字母的保留
_NUMBER = re.compile(
    r"(?<![A-Za-z0-9.,])"
    r"(?:\d[\d,]*(?:\.\d+)?\s?%|\d[\d,]*\.\d+|\d{1,3}(?:,\d{3})+|\d{2,})"
    r"(?![A-Za-z0-9])"
)


def strip_numbers(text: str) -> str:
    cleaned = re.sub(r"\(\s*\)", "", _NUMBER.sub("", text))  # 去掉数字后留下的空括号
    cleaned = re.sub(r"\s+([.,;:])", r"\1", cleaned)  # “at kg .” → “at kg.”
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def summarize(llm: LLMClient, summary: str | None, turns: list[tuple[str, str]]) -> str:
    """把新的几轮并进摘要，返回新摘要（不含数字）。"""
    lines = [f"Summary so far: {summary or '(none yet)'}", "", "New turns:"]
    for q, a in turns:
        lines += [f"Researcher: {q[:500]}", f"Assistant: {a[:800]}"]
    out, _ = llm.complete_json(SUMMARY_PROMPT, "\n".join(lines))
    text = str(out.get("summary") or "").strip()
    words = text.split()
    if len(words) > SUMMARY_WORDS * 1.5:  # 太长就截断，不让摘要越滚越大
        text = " ".join(words[: int(SUMMARY_WORDS * 1.5)])
    return strip_numbers(text) or (summary or "")


def summary_message(summary: str) -> dict:
    return {
        "role": "system",
        "content": "Summary of the earlier part of this conversation (numbers left out: look them up again "
        f"with a tool if you need them): {summary}",
    }
