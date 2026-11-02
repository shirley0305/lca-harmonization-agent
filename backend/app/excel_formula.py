"""一个很小的 Excel 公式计算器（第 6 项：从问卷原始答案推算数量）。

为什么自己写：专家计算表里的公式只用到数字、单元格、加减乘除、乘方、百分号和 4 个函数
SUM、AVERAGE、ROUND、ROUNDUP（11/2 统计 18 个合同：1,489 个数量公式和它们用到的参数），
不需要完整的 Excel。自己写的好处是：
- 安全：不用 eval，认不出的写法直接报错（上传文件不可信）
- 能说清楚：同一棵语法树既能算数，也能翻译成人能看懂的式子（单元格 → 参数名）

用法：Formula.parse("=H15*H22*0.6") → .refs（用到的单元格）、.evaluate(取值函数)
"""

import re
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, Decimal
from typing import Protocol

from openpyxl.utils.cell import column_index_from_string, get_column_letter


class FormulaError(ValueError):
    """公式里有认不出的写法（函数、文字、错误值…）或算不出来（除以 0、空单元格）。"""


# ---------- 词法：把公式切成一个个记号 ----------

_TOKEN = re.compile(
    r"""\s*(?:
      (?P<func>[A-Z][A-Z0-9._]*)\(
    | (?P<number>\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)
    | (?P<ref>(?:(?:'[^']+'|[A-Za-z_][\w.]*)!)?\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?)
    | (?P<op>[-+*/^%(),])
    )""",
    re.VERBOSE,
)


@dataclass(frozen=True)
class Ref:
    """一个单元格（或区域 A1:A3）；sheet = None 表示同一张表。"""

    sheet: str | None
    col: int  # 从 1 开始
    row: int
    col2: int | None = None
    row2: int | None = None

    @property
    def cells(self) -> list[tuple[str | None, int, int]]:
        if self.col2 is None or self.row2 is None:
            return [(self.sheet, self.col, self.row)]
        return [
            (self.sheet, c, r)
            for r in range(min(self.row, self.row2), max(self.row, self.row2) + 1)
            for c in range(min(self.col, self.col2), max(self.col, self.col2) + 1)
        ]

    @property
    def address(self) -> str:
        a = f"{get_column_letter(self.col)}{self.row}"
        if self.col2 is not None and self.row2 is not None:
            a += f":{get_column_letter(self.col2)}{self.row2}"
        return f"'{self.sheet}'!{a}" if self.sheet else a


def _parse_ref(text: str) -> Ref:
    sheet = None
    if "!" in text:
        sheet, text = text.rsplit("!", 1)
        sheet = sheet.strip("'")
    parts = text.replace("$", "").split(":")
    cells = []
    for p in parts:
        m = re.fullmatch(r"([A-Z]{1,3})(\d+)", p)
        if not m:
            raise FormulaError(f"Cannot read the cell '{p}'.")
        cells.append((column_index_from_string(m.group(1)), int(m.group(2))))
    if len(cells) == 1:
        return Ref(sheet, *cells[0])
    return Ref(sheet, cells[0][0], cells[0][1], cells[1][0], cells[1][1])


def _tokens(text: str) -> list[tuple[str, str]]:
    out, pos = [], 0
    text = text.rstrip()
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise FormulaError(f"Cannot read '{text[pos : pos + 12]}'.")
        kind = m.lastgroup
        out.append((kind, m.group(kind)))
        pos = m.end()
    return out


# ---------- 语法树 ----------


@dataclass(frozen=True)
class Num:
    value: float


@dataclass(frozen=True)
class Cell:
    ref: Ref


@dataclass(frozen=True)
class Unary:
    op: str  # "-"、"+"、"%"（百分号：除以 100）
    arg: "Node"


@dataclass(frozen=True)
class Binary:
    op: str
    left: "Node"
    right: "Node"


@dataclass(frozen=True)
class Func:
    name: str  # 大写：SUM、AVERAGE、ROUND…
    args: tuple["Node", ...]


Node = Num | Cell | Unary | Binary | Func

# 支持的函数：参数个数（None = 任意多个，可以是区域）
FUNCTIONS: dict[str, int | None] = {
    "SUM": None,
    "AVERAGE": None,
    "MIN": None,
    "MAX": None,
    "ROUND": 2,
    "ROUNDUP": 2,
    "ROUNDDOWN": 2,
}

# 优先级（和 Excel 一样）：^ 高于 * /，* / 高于 + -
_PRECEDENCE = {"+": 1, "-": 1, "*": 2, "/": 2, "^": 3}


class _Parser:
    def __init__(self, tokens):
        self.tokens = tokens
        self.i = 0

    def peek(self):
        return self.tokens[self.i] if self.i < len(self.tokens) else (None, None)

    def take(self, value=None):
        tok = self.peek()
        if tok[0] is None or (value is not None and tok[1] != value):
            raise FormulaError(f"Expected '{value}'.")
        self.i += 1
        return tok

    def expression(self, min_prec=1) -> Node:
        left = self.unary()
        while True:
            kind, op = self.peek()
            if kind != "op" or op not in _PRECEDENCE or _PRECEDENCE[op] < min_prec:
                return left
            self.take()
            # ^ 在 Excel 里从左往右算；其他也是左结合
            right = self.expression(_PRECEDENCE[op] + 1)
            left = Binary(op, left, right)

    def unary(self) -> Node:
        kind, op = self.peek()
        if kind == "op" and op in "+-":
            self.take()
            return Unary(op, self.unary())
        node = self.primary()
        while self.peek() == ("op", "%"):
            self.take()
            node = Unary("%", node)
        return node

    def primary(self) -> Node:
        kind, value = self.peek()
        if kind == "number":
            self.take()
            return Num(float(value))
        if kind == "ref":
            self.take()
            return Cell(_parse_ref(value))
        if kind == "op" and value == "(":
            self.take()
            node = self.expression()
            self.take(")")
            return node
        if kind == "func":
            self.take()
            name = value.upper().removeprefix("_XLFN.")
            if name not in FUNCTIONS:
                raise FormulaError(f"The function {value} is not supported.")
            args = [self.expression()]
            while self.peek() == ("op", ","):
                self.take()
                args.append(self.expression())
            self.take(")")
            if FUNCTIONS[name] is not None and len(args) != FUNCTIONS[name]:
                raise FormulaError(f"{name} needs {FUNCTIONS[name]} arguments.")
            return Func(name, tuple(args))
        raise FormulaError("Unexpected end of the formula.")


# ---------- 计算 ----------


class Lookup(Protocol):
    """取一个单元格的数值：lookup(表名或 None, 列, 行)。空单元格返回 blank（算术里 Excel 当 0；
    SUM / AVERAGE 跳过，所以传 blank=None）；文字等算不了的抛 FormulaError。"""

    def __call__(
        self, sheet: str | None, col: int, row: int, blank: float | None = 0.0
    ) -> float | None: ...


def _eval(node: Node, lookup: Lookup) -> float:
    if isinstance(node, Num):
        return node.value
    if isinstance(node, Cell):
        cells = node.ref.cells
        if len(cells) != 1:
            raise FormulaError(f"A range ({node.ref.address}) can only be used in SUM.")
        return lookup(*cells[0])
    if isinstance(node, Unary):
        v = _eval(node.arg, lookup)
        return -v if node.op == "-" else v / 100 if node.op == "%" else v
    if isinstance(node, Func):
        return _call(node, lookup)
    a, b = _eval(node.left, lookup), _eval(node.right, lookup)
    if node.op == "+":
        return a + b
    if node.op == "-":
        return a - b
    if node.op == "*":
        return a * b
    if node.op == "/":
        if b == 0:
            raise FormulaError("Division by zero.")
        return a / b
    return a**b


def _values(args, lookup: Lookup) -> list[float]:
    """SUM / AVERAGE / MIN / MAX 的参数：区域里的数字都取出来，跳过空格和文字（和 Excel 一样）。"""
    out = []
    for arg in args:
        if isinstance(arg, Cell):
            for c in arg.ref.cells:
                try:
                    out.append(lookup(*c, blank=None))
                except FormulaError:
                    continue
        else:
            out.append(_eval(arg, lookup))
    return [v for v in out if v is not None]


def _round(value: float, digits: int, mode) -> float:
    """Excel 的舍入：ROUND 四舍五入（.5 远离 0）、ROUNDUP 远离 0、ROUNDDOWN 靠近 0。"""
    step = Decimal(1).scaleb(-digits)
    return float(Decimal(repr(value)).quantize(step, rounding=mode))


def _call(node: "Func", lookup: Lookup) -> float:
    if node.name in ("ROUND", "ROUNDUP", "ROUNDDOWN"):
        value, digits = (_eval(a, lookup) for a in node.args)
        mode = {
            "ROUND": ROUND_HALF_UP,
            "ROUNDUP": ROUND_UP,
            "ROUNDDOWN": ROUND_DOWN,
        }[node.name]
        return _round(value, int(digits), mode)
    values = _values(node.args, lookup)
    if node.name == "SUM":
        return sum(values)
    if not values:
        raise FormulaError(f"{node.name} of empty cells.")
    if node.name == "AVERAGE":
        return sum(values) / len(values)
    return min(values) if node.name == "MIN" else max(values)


def _refs(node: Node) -> list[Ref]:
    if isinstance(node, Cell):
        return [node.ref]
    if isinstance(node, Unary):
        return _refs(node.arg)
    if isinstance(node, Binary):
        return _refs(node.left) + _refs(node.right)
    if isinstance(node, Func):
        return [r for a in node.args for r in _refs(a)]
    return []


@dataclass(frozen=True)
class Formula:
    text: str
    tree: Node

    @classmethod
    def parse(cls, text: str) -> "Formula":
        body = text.removeprefix("=")
        parser = _Parser(_tokens(body))
        tree = parser.expression()
        if parser.i != len(parser.tokens):
            raise FormulaError(f"Cannot read the formula '{text}'.")
        return cls(text, tree)

    @property
    def refs(self) -> list[Ref]:
        return _refs(self.tree)

    def evaluate(self, lookup: Lookup) -> float:
        return _eval(self.tree, lookup)
