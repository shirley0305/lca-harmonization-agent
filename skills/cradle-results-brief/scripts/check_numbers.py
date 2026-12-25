"""Check that every number in a written brief appears in CRADLE tool results.

Usage:  python check_numbers.py brief.md tool_results.json [more.json ...]

A number in the brief is "found" when some number in the tool results gives the same value at the
brief's precision: 0.6889 in a result matches 0.69 in the brief; a share 0.726 matches 72.6% or 73%.
Small whole numbers (0–10: list positions, "two activities"), years (1990–2100) and Scope 1/2/3 are
not checked. Exit code 1 if anything is not found, so an agent can loop until the brief passes.

Standard library only: the script runs wherever the skill is installed, without CRADLE's code.
"""

import json
import re
import sys
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

NUMBER = re.compile(
    r"(?<![\w.])[-−]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.])[-−]?\d+(?:\.\d+)?"
)
SCOPE = re.compile(r"scope\s*$", re.IGNORECASE)


def numbers_in_text(text: str) -> list[tuple[str, Decimal, bool]]:
    """(as written, value, is a percentage) for each number worth checking."""
    out = []
    for m in NUMBER.finditer(text):
        raw = m.group(0)
        if SCOPE.search(text[max(0, m.start() - 8) : m.start()]):
            continue  # "Scope 3"
        try:
            value = Decimal(raw.replace(",", "").replace("−", "-"))
        except InvalidOperation:
            continue
        percent = text[m.end() : m.end() + 2].lstrip().startswith("%")
        if (
            not percent
            and value == value.to_integral()
            and (0 <= value <= 10 or 1990 <= value <= 2100)
        ):
            continue
        out.append((raw, value, percent))
    return out


def numbers_in_json(data) -> list[Decimal]:
    found: list[Decimal] = []
    if isinstance(data, bool):
        return found
    if isinstance(data, int | float):
        found.append(Decimal(repr(data)))
    elif isinstance(data, str):
        found += [v for _, v, _ in numbers_in_text(data)]
    elif isinstance(data, dict):
        for v in data.values():
            found += numbers_in_json(v)
    elif isinstance(data, list):
        for v in data:
            found += numbers_in_json(v)
    return found


def decimals(d: Decimal) -> int:
    return max(0, -d.as_tuple().exponent)


def matches(written: Decimal, percent: bool, source: Decimal) -> bool:
    """Same value at the precision the brief used (a share may be written as a percentage)."""
    places = Decimal(1).scaleb(-decimals(written))
    candidates = [source, source * 100] if percent else [source]
    return any(
        c.quantize(places, rounding=ROUND_HALF_UP) == written for c in candidates
    )


def check(brief: str, results: list) -> list[str]:
    pool = numbers_in_json(results)
    missing = []
    for raw, value, percent in numbers_in_text(brief):
        if not any(matches(abs(value), percent, abs(s)) for s in pool):
            missing.append(raw + ("%" if percent else ""))
    return missing


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2
    brief = Path(argv[1]).read_text(encoding="utf-8")
    results = [json.loads(Path(p).read_text(encoding="utf-8")) for p in argv[2:]]
    missing = check(brief, results)
    if missing:
        print("Numbers not found in the tool results:")
        for m in missing:
            print(f"  {m}")
        return 1
    print("All numbers in the brief are in the tool results.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
