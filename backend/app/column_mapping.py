"""表头识别 + 列映射（#7 ①，FR-03）：专家三种固定版式以外的活动表（任何公司交来的 Excel / CSV）。

为什么要它：前三种版式按“认识的表头”读；别的公司的表，列名千奇百怪（Qty、UoM、Phase…）、顺序也不同。
FR-03：找到表头行，把列对应到 活动名 / 数量 / 单位 / 阶段 / 过程 / 输入输出；拿不准的标出来让研究员设定。

三步：
1. 找表头行：前 30 行里“像列名的词”最多的那一行（前几行常是标题、公司名）
2. 猜每列的含义：先用同义词规则 + 看列里的内容（如全是 input / output 就是方向列）；
   规则认不出的列再问 LLM——**只发列标题**，不发数据（数据最小化）；没配置 LLM 也能用
3. 研究员在页面上确认 / 改（needs_review = 要看一眼）后，按确认的映射读表：一行一条活动

LLM 只负责“猜”，读表和数字全部是确定性代码；导入用的永远是研究员确认过的映射。
"""

import re
from dataclasses import dataclass, field

from app.agent.llm import LLMClient, LLMError
from app.matrix_extract import ExtractedFlow, MatrixExtractError, MatrixExtraction

MAPPED_TABLE = "mapped_table"  # 第四条路：按研究员确认的列映射读的表
IGNORE = "ignore"
ROLES = ("name", "quantity", "unit", "stage", "process", "flow_type")
REQUIRED = ("name", "quantity")
ROLE_LABELS = {  # 给 LLM 和页面看的说明
    "name": "activity name (what was used or produced)",
    "quantity": "quantity / amount (a number)",
    "unit": "unit of the quantity",
    "stage": "life cycle stage / phase",
    "process": "process or step within a stage",
    "flow_type": "input or output direction",
}
# 同义词（小写、去标点后比较）。整格相同 → 很确定；包含其中一个词 → 比较确定
SYNONYMS = {
    "name": (
        "activity",
        "activity data",
        "activity name",
        "activity description",
        "item",
        "item description",
        "description",
        "flow",
        "flow name",
        "material",
        "resource",
        "input name",
    ),
    "quantity": (
        "quantity",
        "qty",
        "amount",
        "activity data amount",
        "value",
        "consumption",
        "usage",
        "total quantity",
    ),
    "unit": (
        "unit",
        "units",
        "uom",
        "unit of measure",
        "unit of measurement",
        "units ref flow",
    ),
    "stage": ("stage", "life cycle stage", "lifecycle stage", "lca stage", "phase"),
    "process": ("process", "process name", "step", "operation", "activity group"),
    "flow_type": (
        "input output",
        "input output intermediate",
        "io",
        "i o",
        "direction",
        "flow type",
        "in out",
    ),
}
SURE, LIKELY = 0.95, 0.85
CONFIDENT = 0.8  # 低于它 → needs_review
HEADER_SEARCH_ROWS = 30
SAMPLE_ROWS = 20  # 看前 20 行数据判断一列的内容


@dataclass
class ColumnGuess:
    index: int  # 0 起算的列号
    label: str  # 表头文字
    role: str  # ROLES 之一或 ignore
    confidence: float
    source: str  # rule / content / llm / none
    needs_review: bool


@dataclass
class TableGuess:
    header_row: int  # Excel 行号（1 起算）
    columns: list[ColumnGuess]
    warnings: list[str] = field(default_factory=list)
    llm_tokens: int = 0


def norm(text) -> str:
    """小写、去掉标点和多余空格：“Input/Output” → “input output”。"""
    return re.sub(
        r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", str(text or "").lower())
    ).strip()


def to_number(value) -> float | None:
    """单元格 → 数字；“1,234.5” 这样的文字也认；认不出返回 None。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return float(value)
    text = str(value).strip().replace(",", "")
    try:
        return float(text)
    except ValueError:
        return None


def _rule_role(label: str) -> tuple[str | None, float]:
    key = norm(label)
    if not key:
        return None, 0.0
    for role, words in SYNONYMS.items():
        if key in words:
            return role, SURE
    tokens = set(key.split())
    for role, words in SYNONYMS.items():
        # 包含一个单词同义词（如 “Item description” 里的 description）
        if any(w in tokens for w in words if " " not in w and len(w) > 2):
            return role, LIKELY
    return None, 0.0


def detect_header(rows: list[list]) -> int:
    """表头在第几行（0 起算）：前 30 行里能对上同义词的格子最多的那一行；都对不上时取第一行
    “有两个以上文字格、下一行有数字” 的行；再不行就是第 0 行。"""
    best, best_score = None, 1  # 至少要对上 2 个
    for idx, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
        score = sum(1 for v in row if isinstance(v, str) and _rule_role(v)[0])
        if score > best_score:
            best, best_score = idx, score
    if best is not None:
        return best
    for idx, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
        texts = [v for v in row if isinstance(v, str) and v.strip()]
        following = rows[idx + 1] if idx + 1 < len(rows) else []
        if len(texts) >= 2 and any(to_number(v) is not None for v in following):
            return idx
    return 0


def _column_values(rows: list[list], header_idx: int, col: int) -> list:
    data = rows[header_idx + 1 : header_idx + 1 + SAMPLE_ROWS]
    return [r[col] for r in data if col < len(r) and r[col] not in (None, "")]


def guess_columns(
    rows: list[list], header_idx: int | None = None, llm: LLMClient | None = None
) -> TableGuess:
    """猜每一列的含义。header_idx 为 None 时自己找表头行。"""
    if header_idx is None:
        header_idx = detect_header(rows)
    header = rows[header_idx] if header_idx < len(rows) else []
    width = max(
        (len(r) for r in rows[header_idx : header_idx + 1 + SAMPLE_ROWS]), default=0
    )
    columns: list[ColumnGuess] = []
    for col in range(width):
        label = (
            str(header[col]).strip()
            if col < len(header) and header[col] is not None
            else ""
        )
        values = _column_values(rows, header_idx, col)
        if not label and not values:
            continue  # 整列空：不列出
        role, conf = _rule_role(label)
        source = "rule" if role else "none"
        numeric = sum(to_number(v) is not None for v in values)
        directions = sum(norm(v) in ("input", "output") for v in values)
        if role is None and values and directions == len(values):
            role, conf, source = "flow_type", 0.9, "content"  # 全是 input / output
        if role == "quantity" and values and numeric < len(values) / 2:
            conf = min(conf, 0.5)  # 叫“数量”却大多不是数字：要看一眼
        columns.append(
            ColumnGuess(col, label, role or IGNORE, conf, source, conf < CONFIDENT)
        )

    guess = TableGuess(header_row=header_idx + 1, columns=columns)
    unresolved = [c for c in columns if c.source == "none" and c.label]
    if unresolved and llm is not None:
        _ask_llm(guess, unresolved, llm)
    _resolve_duplicates(guess)
    # 数量列还没有：把一列大多是数字的标为候选（要看一眼）
    if not any(c.role == "quantity" for c in columns):
        for c in columns:
            values = _column_values(rows, header_idx, c.index)
            if (
                c.role == IGNORE
                and values
                and sum(to_number(v) is not None for v in values) >= len(values) * 0.8
            ):
                c.role, c.confidence, c.source, c.needs_review = (
                    "quantity",
                    0.5,
                    "content",
                    True,
                )
                break
    for role in REQUIRED:
        if not any(c.role == role for c in columns):
            guess.warnings.append(
                f"No column was recognised as the {ROLE_LABELS[role]}; choose it by hand."
            )
    return guess


LLM_SYSTEM = (
    "You map the column titles of a spreadsheet of life cycle assessment activity data. "
    "Possible meanings: "
    + "; ".join(f"{r} = {d}" for r, d in ROLE_LABELS.items())
    + f"; {IGNORE} = anything else (notes, sources, remarks, emission factors, results). "
    'Answer with JSON only: {"columns": [{"index": <int>, "role": "<meaning>", '
    '"confidence": <0-1>}]}. Include every index you are asked about exactly once.'
)


def _ask_llm(guess: TableGuess, unresolved: list[ColumnGuess], llm: LLMClient) -> None:
    """只发列标题（所有列的标题给上下文，只问认不出的那几列）。"""
    titles = "\n".join(f"{c.index}: {c.label}" for c in guess.columns if c.label)
    asked = ", ".join(str(c.index) for c in unresolved)
    user = f"Column titles (index: title):\n{titles}\n\nGive the meaning of columns {asked}."
    try:
        answer, tokens = llm.complete_json(LLM_SYSTEM, user)
    except LLMError:
        guess.warnings.append(
            "The AI suggestion for unrecognised columns is not available; set them by hand."
        )
        return
    guess.llm_tokens = tokens
    by_index = {c.index: c for c in unresolved}
    items = answer.get("columns") if isinstance(answer, dict) else None
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        c = by_index.get(item.get("index"))
        role = item.get("role")
        conf = to_number(item.get("confidence"))
        if c is None or role not in (*ROLES, IGNORE) or conf is None:
            continue  # 不合法的回答不用：那一列照旧留给研究员
        conf = max(0.0, min(conf, 1.0))
        c.role, c.confidence, c.source = role, conf, "llm"
        c.needs_review = conf < CONFIDENT
        by_index.pop(c.index)


def _resolve_duplicates(guess: TableGuess) -> None:
    """同一个含义只能给一列：最有把握的那列留着，其余改为 ignore 并标出来。"""
    for role in ROLES:
        same = [c for c in guess.columns if c.role == role]
        if len(same) < 2:
            continue
        keep = max(same, key=lambda c: c.confidence)
        for c in same:
            if c is not keep:
                c.role, c.needs_review = IGNORE, True
        guess.warnings.append(
            f"Several columns look like the {ROLE_LABELS[role]}; "
            f"'{keep.label}' was chosen, check the others."
        )


# ---------- 按确认的映射读表 ----------


def extract_mapped(
    rows: list[list], header_row: int, mapping: dict[int, str], sheet: str
) -> MatrixExtraction:
    """一行一条活动。header_row 是 Excel 行号；mapping = 列号 → 含义（没列出的列 = ignore）。"""
    chosen = {col: role for col, role in mapping.items() if role != IGNORE}
    bad = sorted({r for r in chosen.values() if r not in ROLES})
    if bad:
        raise MatrixExtractError(
            "bad_mapping", f"Unknown column meaning: {', '.join(bad)}."
        )
    roles = list(chosen.values())
    duplicated = sorted({r for r in roles if roles.count(r) > 1})
    if duplicated:
        raise MatrixExtractError(
            "bad_mapping",
            "Each meaning can be given to one column only: "
            + ", ".join(ROLE_LABELS[r] for r in duplicated)
            + ".",
        )
    missing = [r for r in REQUIRED if r not in roles]
    if missing:
        raise MatrixExtractError(
            "mapping_incomplete",
            "Choose the column for the "
            + " and the ".join(ROLE_LABELS[r] for r in missing)
            + ".",
        )
    col = {role: c for c, role in chosen.items()}
    if not 1 <= header_row <= len(rows):
        raise MatrixExtractError(
            "bad_mapping", f"Header row {header_row} is outside the sheet."
        )

    def cell(row, role):
        c = col.get(role)
        return row[c] if c is not None and c < len(row) else None

    result = MatrixExtraction(
        sheet=sheet, header_row=header_row, stages=[], layout=MAPPED_TABLE
    )
    result.columns = {str(c): role for c, role in sorted(chosen.items())}
    stage = process = ""
    totals = 0
    for idx in range(header_row, len(rows)):
        row = rows[idx]
        excel_row = idx + 1
        # 阶段、过程：合并单元格只写在每组第一行 → 往下沿用
        if str(cell(row, "stage") or "").strip():
            stage = str(cell(row, "stage")).strip()
            if stage not in result.stages:
                result.stages.append(stage)
        if str(cell(row, "process") or "").strip():
            process = str(cell(row, "process")).strip()
        name = str(cell(row, "name") or "").strip()
        if not name:
            continue
        if norm(name).startswith(("total", "sum", "subtotal", "grand total")):
            totals += 1
            continue  # 合计行不是活动（否则会重复计算）
        value = to_number(cell(row, "quantity"))
        if not value:
            result.empty_rows.append(excel_row)
            continue
        direction = norm(cell(row, "flow_type"))
        flow_type = direction if direction in ("input", "output") else None
        if value < 0:
            result.warnings.append(
                f"Row {excel_row} ({name}): negative quantity ({value})."
            )
        result.flows.append(
            ExtractedFlow(
                source_row=excel_row,
                name=name,
                unit=str(cell(row, "unit") or "").strip(),
                flow_type=flow_type,
                stage=stage,
                quantity=abs(value),
                raw_value=value,
                process=process or stage or "Activities",
            )
        )
    if totals:
        result.warnings.append(f"{totals} rows that look like totals were skipped.")
    if "stage" not in col:
        result.warnings.append(
            "No stage column: the activities were imported without a life cycle stage."
        )
    if not result.flows:
        raise MatrixExtractError(
            "no_activities", "No rows with an activity name and a quantity were found."
        )
    return result
