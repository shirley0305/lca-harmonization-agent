"""发给 LLM 之前的脱敏：把客户公司名换成 [company]（数据最小化，见 Project 文档 00）。

公司名单不写进代码：放在 data/private/company_names.txt（每行一个，不进 Git），
也可以用环境变量 COMPANY_NAMES_FILE 指定别的文件。文件不存在时不替换（例如 CI、对外演示）。
"""

import os
import re
from functools import cache
from pathlib import Path

from app.db import ROOT_DIR


@cache
def company_names() -> tuple[str, ...]:
    path = Path(
        os.getenv("COMPANY_NAMES_FILE", ROOT_DIR / "data/private/company_names.txt")
    )
    if not path.exists():
        return ()
    lines = path.read_text(encoding="utf-8").splitlines()
    return tuple(line.strip() for line in lines if line.strip())


def scrub(text: str, names: tuple[str, ...] | None = None) -> str:
    for name in company_names() if names is None else names:
        text = re.sub(rf"\b{re.escape(name)}\b", "[company]", text, flags=re.IGNORECASE)
    return text
