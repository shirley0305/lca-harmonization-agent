"""MCP server（app/mcp_server.py）的测试：用 MCP 官方客户端在进程内连上 server，走真正的协议。

数据用 test_api_results.py 的虚构数据集（手算写在那里）：每功能单位 GWP 合计 0.688851。
"""

# ruff: noqa: F811
# ↑ 测试环境 engine 写在 test_api_results.py，导入后 pytest 按参数名交给下面的测试

import asyncio
import json

import pytest
from mcp import Client
from sqlalchemy.orm import Session
from test_api_results import HAND_GWP, REFERENCE, build, engine  # noqa: F401

from app.agent.ask import TOOLS
from app.mcp_server import create_server


def call(engine, tool: str, args: dict | None = None):
    """连上 server、调一个工具，返回 (是否出错, 内容)。"""

    async def go():
        server = create_server(lambda: Session(engine))
        async with Client(server) as client:
            return await client.call_tool(tool, args or {})

    r = asyncio.run(go())
    text = r.content[0].text
    return r.is_error, (text if r.is_error else json.loads(text))


def tools(engine):
    async def go():
        async with Client(create_server(lambda: Session(engine))) as client:
            return (await client.list_tools()).tools

    return {t.name: t for t in asyncio.run(go())}


def test_every_ask_tool_is_offered_read_only_with_typed_parameters(engine):
    listed = tools(engine)
    assert set(listed) == set(TOOLS) | {"list_studies"}
    assert all(t.annotations.read_only_hint for t in listed.values())
    details = listed["activity_details"].input_schema
    assert details["properties"]["activity_id"]["type"] == "integer"
    assert set(details["required"]) == {"study_id", "activity_id"}
    assert "required" not in listed["hotspots"].input_schema or listed[
        "hotspots"
    ].input_schema["required"] == ["study_id"]
    assert listed["hotspots"].description == TOOLS["hotspots"].description


def test_list_studies_then_numbers_come_from_the_calculation(engine):
    dp = build(engine)
    error, out = call(engine, "list_studies")
    assert not error
    study = next(s for s in out["studies"] if s["study_id"] == dp)
    assert study["activities"] > 0

    error, hot = call(engine, "hotspots", {"study_id": dp})
    assert not error
    assert hot["total_per_functional_unit"] == pytest.approx(
        HAND_GWP / REFERENCE, rel=1e-3
    )
    error, top = call(engine, "top_activities", {"study_id": dp, "n": 1})
    assert not error and len(top["activities"]) == 1


def test_mistakes_come_back_as_tool_errors(engine):
    dp = build(engine)
    error, text = call(engine, "overview", {"study_id": 999})
    assert error and "No study 999" in text and "list_studies" in text
    error, text = call(engine, "hotspots", {"study_id": dp, "category": "nope"})
    assert error and "Unknown impact category 'nope'" in text
    error, text = call(engine, "activity_details", {"study_id": dp, "activity_id": 0})
    assert error and "No activity 0" in text


def test_method_notes_need_no_study(engine):
    """12/14 RAG：methodology 不要 study_id，返回方法说明的小节。"""
    assert tools(engine)["methodology"].input_schema["required"] == ["question"]
    error, out = call(
        engine, "methodology", {"question": "How is the 95% range calculated?"}
    )
    assert not error
    assert out["sections"][0]["source"].startswith("Data quality and uncertainty")
