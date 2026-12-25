"""Agent Skills（skills/，12/25）：格式对、只用 MCP server 真有的工具和参数、附带的数字核对脚本管用。

为什么要测：skill 是写给别的 Agent 看的说明书，工具改名或删参数后它不会报错，只会悄悄失效；
这里把 SKILL.md 里写的工具名、参数名和 MCP server 实际开放的对一遍。
"""

import asyncio
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from mcp import Client
from sqlalchemy.orm import Session

from app.mcp_server import create_server

SKILLS = Path(__file__).resolve().parents[2] / "skills"
SKILL_DIRS = sorted(p for p in SKILLS.iterdir() if (p / "SKILL.md").exists())
sys.path.insert(0, str(SKILLS / "cradle-results-brief" / "scripts"))

import check_numbers


def frontmatter(path: Path) -> tuple[dict[str, str], str]:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.DOTALL)
    assert m, f"{path} has no YAML frontmatter"
    fields = dict(line.split(": ", 1) for line in m.group(1).splitlines())
    return fields, m.group(2)


@pytest.fixture(scope="module")
def mcp_tools():
    async def go():
        async with Client(create_server(lambda: Session())) as client:
            return (await client.list_tools()).tools

    tools = asyncio.run(go())
    params = {p for t in tools for p in (t.input_schema.get("properties") or {})}
    return {t.name for t in tools}, params


def test_there_are_skills():
    assert len(SKILL_DIRS) >= 3


@pytest.mark.parametrize("folder", SKILL_DIRS, ids=lambda p: p.name)
def test_skill_format(folder):
    fields, body = frontmatter(folder / "SKILL.md")
    assert set(fields) == {"name", "description"}
    assert fields["name"] == folder.name
    assert (
        re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", fields["name"])
        and len(fields["name"]) <= 64
    )
    assert 50 <= len(fields["description"]) <= 1024 and "<" not in fields["description"]
    assert (
        "Use when" in fields["description"]
    )  # 说清楚什么时候用：Agent 靠这一句决定加载哪个 skill
    assert len(body.split()) < 800  # 正文短：细节放 references/，用到时才读
    for link in re.findall(r"\]\(([^)]+)\)", body):  # 链接到的附带文件都在
        assert (folder / link).exists(), link


@pytest.mark.parametrize("folder", SKILL_DIRS, ids=lambda p: p.name)
def test_skill_only_names_tools_the_mcp_server_offers(folder, mcp_tools):
    names, params = mcp_tools
    _, body = frontmatter(folder / "SKILL.md")
    mentioned = set(re.findall(r"`([a-z_]+)`", body))
    unknown = (
        {
            m
            for m in mentioned
            if "_" in m
            or m
            in {
                "overview",
                "hotspots",
                "sensitivity",
                "uncertainty",
                "completeness",
                "methodology",
            }
        }
        - names
        - params
    )
    assert not unknown, (
        f"{folder.name} mentions {unknown}, which the MCP server does not offer"
    )
    assert mentioned & names  # 至少用到一个工具


RESULTS = [
    {"total": 0.688851, "unit": "kg CO2-eq", "range": [0.5213, 0.9478]},
    {"stages": [{"stage": "Operations", "share": 0.7261, "value": 0.50016}]},
    {"text": "Scope 2 is 1,204.5 kg"},
]


def test_numbers_found_with_rounding_and_percentages():
    brief = "Total 0.69 kg CO2-eq (95% range 0.52 to 0.95). Operations is 72.6% (73%) at 0.500. Scope 3 is small. 1,204.5 kg in two stages, 2026."
    assert check_numbers.check(brief, RESULTS) == []


def test_numbers_not_in_the_results_are_listed():
    brief = "Total 0.71 kg, Operations 80%, saving 12.5 kg."
    assert check_numbers.check(brief, RESULTS) == ["0.71", "80%", "12.5"]


def test_the_script_exits_1_until_the_brief_passes(tmp_path):
    script = SKILLS / "cradle-results-brief" / "scripts" / "check_numbers.py"
    (tmp_path / "r.json").write_text(json.dumps(RESULTS))
    (tmp_path / "bad.md").write_text("Total 0.71 kg.")
    (tmp_path / "good.md").write_text("Total 0.69 kg.")
    run = lambda name: subprocess.run(
        [sys.executable, str(script), str(tmp_path / name), str(tmp_path / "r.json")],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    bad = run("bad.md")
    assert bad.returncode == 1 and "0.71" in bad.stdout
    assert run("good.md").returncode == 0
