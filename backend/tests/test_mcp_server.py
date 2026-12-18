"""MCP server（app/mcp_server.py）的测试：用 MCP 官方客户端在进程内连上 server，走真正的协议。

数据用 test_api_results.py 的虚构数据集（手算写在那里）：每功能单位 GWP 合计 0.688851。
"""

# ruff: noqa: F811
# ↑ 测试环境 engine 写在 test_api_results.py，导入后 pytest 按参数名交给下面的测试

import asyncio
import json

import pytest
from mcp import Client
from mcp.shared.exceptions import MCPError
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


# ---- 12/18：resources、prompts、completion ----


def session_run(engine, fn):
    """连上 server，把 client 交给 fn（async），返回 fn 的结果。"""

    async def go():
        async with Client(create_server(lambda: Session(engine))) as client:
            return await fn(client)

    return asyncio.run(go())


def test_resources_list_studies_and_method_notes(engine):
    dp = build(engine)

    async def fn(client):
        listed = (await client.list_resources()).resources
        templates = (await client.list_resource_templates()).resource_templates
        studies = await client.read_resource("cradle://studies")
        index = await client.read_resource("cradle://methodology")
        return listed, templates, studies, index

    listed, templates, studies, index = session_run(engine, fn)
    assert {str(r.uri) for r in listed} == {"cradle://studies", "cradle://methodology"}
    assert {t.uri_template for t in templates} == {
        "cradle://studies/{study_id}/summary",
        "cradle://methodology/{doc}",
    }
    rows = json.loads(studies.contents[0].text)["studies"]
    assert any(r["study_id"] == dp for r in rows)
    docs = json.loads(index.contents[0].text)["docs"]
    assert len(docs) == 9
    assert docs[0]["uri"] == "cradle://methodology/" + docs[0]["doc"]


def test_study_summary_uses_the_same_tools(engine):
    dp = build(engine)

    async def fn(client):
        return await client.read_resource(f"cradle://studies/{dp}/summary")

    summary = json.loads(session_run(engine, fn).contents[0].text)
    assert summary["study_id"] == dp
    assert set(summary) >= {"overview", "review_status", "data_issues", "completeness"}
    # 数字和工具一样来自系统的计算
    _, hot = call(engine, "hotspots", {"study_id": dp})
    assert (
        summary["overview"]["study"]
        == call(engine, "overview", {"study_id": dp})[1]["study"]
    )
    assert hot["total_per_functional_unit"] == pytest.approx(
        HAND_GWP / REFERENCE, rel=1e-3
    )


def test_resource_mistakes_are_errors(engine):
    build(engine)

    def read(uri):
        async def fn(client):
            try:
                await client.read_resource(uri)
            except MCPError as e:  # MCP 错误以异常返回
                return str(e)
            return None

        return session_run(engine, fn)

    assert "No study 999" in read("cradle://studies/999/summary")
    assert "must be a number" in read("cradle://studies/abc/summary")
    # 借路径读别的文件：SDK 的路径安全检查先挡住（我们的清单检查是第二层）
    traversal = read("cradle://methodology/..%2F..%2FREADME")
    assert traversal is not None and "methodology" in traversal
    assert "No method note" in read("cradle://methodology/nope")


def test_method_note_is_the_whole_document(engine):
    async def fn(client):
        index = json.loads(
            (await client.read_resource("cradle://methodology")).contents[0].text
        )
        first = index["docs"][0]
        doc = await client.read_resource(first["uri"])
        return first, doc

    first, doc = session_run(engine, fn)
    text = doc.contents[0].text
    assert text.startswith("# " + first["title"])
    assert doc.contents[0].mime_type == "text/markdown"


def test_prompts_give_steps_not_numbers(engine):
    dp = build(engine)

    async def fn(client):
        listed = (await client.list_prompts()).prompts
        got = await client.get_prompt(
            "explain_results", {"study_id": str(dp), "category": "GWP100"}
        )
        review = await client.get_prompt("review_study", {"study_id": str(dp)})
        compare = await client.get_prompt(
            "compare_factor_choice", {"study_id": str(dp), "activity_id": "7"}
        )
        return listed, got, review, compare

    listed, got, review, compare = session_run(engine, fn)
    names = {p.name: p for p in listed}
    assert set(names) == {"review_study", "explain_results", "compare_factor_choice"}
    assert [a.name for a in names["explain_results"].arguments] == [
        "study_id",
        "category",
    ]
    assert [a.required for a in names["explain_results"].arguments] == [True, False]
    text = got.messages[0].content.text
    assert f"study {dp}" in text and "'GWP100'" in text and "hotspots" in text
    assert "Quote only numbers the tools returned" in text
    assert "review_status" in review.messages[0].content.text
    assert "activity 7" in compare.messages[0].content.text
    # 提示模板里提到的工具都真的存在
    for msg in (got, review, compare):
        body = msg.messages[0].content.text
        for word in ("overview", "hotspots", "sensitivity", "activity_details"):
            if word in body:
                assert word in TOOLS


def test_completion_lists_study_ids_and_doc_names(engine):
    dp = build(engine)
    from mcp.types import PromptReference, ResourceTemplateReference

    async def fn(client):
        ids = await client.complete(
            PromptReference(type="ref/prompt", name="review_study"),
            {"name": "study_id", "value": ""},
        )
        docs = await client.complete(
            ResourceTemplateReference(
                type="ref/resource", uri="cradle://methodology/{doc}"
            ),
            {"name": "doc", "value": "07"},
        )
        other = await client.complete(
            PromptReference(type="ref/prompt", name="explain_results"),
            {"name": "category", "value": ""},
        )
        return ids, docs, other

    ids, docs, other = session_run(engine, fn)
    assert str(dp) in ids.completion.values
    assert docs.completion.values == ["07-data-quality-and-uncertainty"]
    assert other.completion.values == []
