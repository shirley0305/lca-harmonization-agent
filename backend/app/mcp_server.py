"""CRADLE 的 MCP server（12/2，求职打磨 ②）：把研究问答 Agent 的工具开放给任何 MCP 客户端（如 Claude Desktop）。

MCP（Model Context Protocol）= AI 应用和外部工具之间的“USB 接口”标准：
工具按统一格式说明自己（名字、参数、用途），任何支持 MCP 的 AI 客户端都能发现并调用，不用为每个客户端各写一套。

这里开放的就是问答 Agent（app/agent/ask.py）的 13 个工具，加一个 list_studies（共 14 个）：
- 同一套确定性代码：数字全部来自系统的计算，外面的 LLM 只决定查什么、怎么组织回答
- 只读：没有任何会改数据的工具（标了 readOnlyHint）

MCP 有三种“原语”（12/18 补齐后三种都用上了），区别在于谁决定用它：
- tools（工具）：模型自己决定调用，像“函数”——查数字、做计算
- resources（资源）：客户端 / 用户决定放进对话，像“可以附上的文件”——研究摘要、方法说明全文
- prompts（提示模板）：用户主动选，像“预设的任务按钮”——检查研究、解释结果、比较因子选择
另外加了补全（completion）：客户端填 study_id 时可以列出已有研究
- 活动名用脱敏后的名字（和问答 Agent 发给 DeepSeek 的一样）；因子名可能是 ecoinvent 的，
  ecoinvent 只能本地用 → 这个 server 只在研究员自己的电脑上、对本机数据库运行（stdio），不部署到云上

运行（Claude Desktop 等客户端会自动启动它，平时不用手动运行）：
  uv run --directory backend python -m app.mcp_server
"""

import json
from collections.abc import Callable
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import (
    ResourceError,
    ResourceNotFoundError,
)
from mcp.server.mcpserver.exceptions import ToolError as McpToolError
from mcp.types import (
    Completion,
    PromptReference,
    ResourceTemplateReference,
    ToolAnnotations,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent.ask import TOOLS, Context, ToolError, load_results
from app.agent.knowledge import KB_DIR
from app.db import SessionLocal
from app.models import Activity, Datapoint, Project

INSTRUCTIONS = """CRADLE is a life cycle assessment (LCA) platform. Each study (datapoint) has activity data,
emission factors reviewed by a researcher, and results per functional unit.
Start with list_studies to get a study_id, then overview. Every number comes from CRADLE's own
calculation: quote it with its unit and do not estimate numbers that no tool returned."""

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

# 研究摘要资源由这几个工具的结果拼成（没有结果时 completeness 会报原因，照样放进去）
SUMMARY_TOOLS = ("overview", "review_status", "data_issues", "completeness")


def methodology_docs(folder=KB_DIR) -> dict[str, tuple[str, str]]:
    """方法说明：文件名（不带 .md）→ (标题, 全文)。"""
    docs = {}
    for f in sorted(folder.glob("*.md")):
        text = f.read_text("utf-8")
        title = next(
            (ln[2:].strip() for ln in text.splitlines() if ln.startswith("# ")),
            f.stem,
        )
        docs[f.stem] = (title, text)
    return docs


def create_server(session_factory: Callable[[], Session] = SessionLocal) -> MCPServer:
    """建 server；测试时传入测试数据库的会话工厂。"""
    server = MCPServer("CRADLE", instructions=INSTRUCTIONS)

    def run(study_id: int, name: str, **args: Any) -> dict:
        """打开数据库、算一次结果，交给问答 Agent 的同一个工具。"""
        with session_factory() as session:
            dp = session.get(Datapoint, study_id)
            if dp is None:
                raise McpToolError(
                    f"No study {study_id}. Call list_studies to see the ids."
                )
            result, no_results = load_results(session, dp)
            ctx = Context(session, dp, result, no_results)
            try:
                return TOOLS[name].run(
                    ctx, {k: v for k, v in args.items() if v is not None}
                )
            except (ToolError, ValueError, TypeError) as e:
                raise McpToolError(str(e)) from e

    def describe(name: str) -> str:
        return TOOLS[name].description

    @server.tool(annotations=READ_ONLY)
    def list_studies() -> dict:
        """All studies (datapoints) in CRADLE with their id, project and number of activities."""
        with session_factory() as session:
            counts = dict(
                session.execute(
                    select(Activity.datapoint_id, func.count()).group_by(
                        Activity.datapoint_id
                    )
                ).all()
            )
            rows = session.execute(
                select(Datapoint.id, Datapoint.name, Project.name)
                .join(Project)
                .order_by(Datapoint.id)
            ).all()
            return {
                "studies": [
                    {
                        "study_id": i,
                        "study": n,
                        "project": p,
                        "activities": counts.get(i, 0),
                    }
                    for i, n, p in rows
                ]
            }

    # 下面每个工具 = 问答 Agent 的同名工具；参数写成有类型的函数参数，客户端才看得到参数说明
    @server.tool(annotations=READ_ONLY, description=describe("overview"))
    def overview(study_id: int) -> dict:
        return run(study_id, "overview")

    @server.tool(annotations=READ_ONLY, description=describe("find_activities"))
    def find_activities(study_id: int, text: str) -> dict:
        return run(study_id, "find_activities", text=text)

    @server.tool(annotations=READ_ONLY, description=describe("activity_details"))
    def activity_details(study_id: int, activity_id: int) -> dict:
        return run(study_id, "activity_details", activity_id=activity_id)

    @server.tool(annotations=READ_ONLY, description=describe("assumptions"))
    def assumptions(study_id: int) -> dict:
        return run(study_id, "assumptions")

    @server.tool(annotations=READ_ONLY, description=describe("review_status"))
    def review_status(study_id: int) -> dict:
        return run(study_id, "review_status")

    @server.tool(annotations=READ_ONLY, description=describe("data_issues"))
    def data_issues(study_id: int) -> dict:
        return run(study_id, "data_issues")

    @server.tool(annotations=READ_ONLY, description=describe("hotspots"))
    def hotspots(study_id: int, category: str | None = None) -> dict:
        return run(study_id, "hotspots", category=category)

    @server.tool(annotations=READ_ONLY, description=describe("top_activities"))
    def top_activities(
        study_id: int, category: str | None = None, n: int | None = None
    ) -> dict:
        return run(study_id, "top_activities", category=category, n=n)

    @server.tool(annotations=READ_ONLY, description=describe("sensitivity"))
    def sensitivity(
        study_id: int,
        category: str | None = None,
        activity_id: int | None = None,
        n: int | None = None,
    ) -> dict:
        return run(
            study_id, "sensitivity", category=category, activity_id=activity_id, n=n
        )

    @server.tool(annotations=READ_ONLY, description=describe("uncertainty"))
    def uncertainty(study_id: int, category: str | None = None) -> dict:
        return run(study_id, "uncertainty", category=category)

    @server.tool(annotations=READ_ONLY, description=describe("ghg_scopes"))
    def ghg_scopes(study_id: int, category: str | None = None) -> dict:
        return run(study_id, "ghg_scopes", category=category)

    @server.tool(annotations=READ_ONLY, description=describe("completeness"))
    def completeness(study_id: int, category: str | None = None) -> dict:
        return run(study_id, "completeness", category=category)

    # ---- resources：可以整份附进对话的内容（只读，和工具同样的数字） ----
    def studies() -> list[dict]:
        return list_studies()["studies"]

    @server.resource(
        "cradle://studies",
        name="studies",
        title="All studies",
        description="Every study in CRADLE with its id, project and number of activities.",
        mime_type="application/json",
    )
    def studies_resource() -> str:
        return json.dumps({"studies": studies()}, ensure_ascii=False)

    @server.resource(
        "cradle://studies/{study_id}/summary",
        name="study_summary",
        title="Study summary",
        description=(
            "One study in one document: goal and scope, totals, factor review progress, "
            "open data issues and what is left out of the result."
        ),
        mime_type="application/json",
    )
    def study_summary(study_id: str) -> str:
        try:
            sid = int(study_id)
        except ValueError as e:
            raise ResourceError(f"study_id must be a number, got {study_id!r}") from e
        summary: dict[str, Any] = {"study_id": sid}
        for name in SUMMARY_TOOLS:
            try:
                summary[name] = run(sid, name)
            except McpToolError as e:
                if name == SUMMARY_TOOLS[0]:  # 研究不存在：整个资源报错
                    raise ResourceNotFoundError(str(e)) from e
                summary[name] = {"not_available": str(e)}
        return json.dumps(summary, ensure_ascii=False)

    docs = methodology_docs()

    @server.resource(
        "cradle://methodology",
        name="methodology_index",
        title="Method notes",
        description="The list of CRADLE's method notes; read one with cradle://methodology/{doc}.",
        mime_type="application/json",
    )
    def methodology_index() -> str:
        return json.dumps(
            {
                "docs": [
                    {"doc": d, "title": t, "uri": f"cradle://methodology/{d}"}
                    for d, (t, _) in docs.items()
                ]
            },
            ensure_ascii=False,
        )

    @server.resource(
        "cradle://methodology/{doc}",
        name="methodology_doc",
        title="Method note",
        description="One of CRADLE's method notes in full (how something is calculated and why).",
        mime_type="text/markdown",
    )
    def methodology_doc(doc: str) -> str:
        if doc not in docs:  # 只认清单里的名字：不能用 ../ 读到别的文件
            raise ResourceNotFoundError(
                f"No method note {doc!r}. Read cradle://methodology for the list."
            )
        return docs[doc][1]

    # ---- prompts：用户主动选的预设任务；只给步骤，数字仍由工具来 ----
    @server.prompt(
        title="Check a study before trusting its results",
        description="What still needs work in one study before its results can be used.",
    )
    def review_study(study_id: int) -> str:
        return (
            f"Check CRADLE study {study_id} before its results are used.\n"
            "1. Call overview, review_status, data_issues and completeness for this study.\n"
            "2. List what still needs work, most important first: factors waiting for review "
            "(low confidence first), open data issues, activities left out of the result.\n"
            "3. For each item say where to fix it in CRADLE (Match & review, Inventory → "
            "Data checks) and how many activities it affects.\n"
            "Quote only numbers the tools returned. If nothing needs work, say so plainly."
        )

    @server.prompt(
        title="Explain the results",
        description="Explain one study's results to someone who is not an LCA expert.",
    )
    def explain_results(study_id: int, category: str | None = None) -> str:
        cat = f" for the impact category {category!r}" if category else ""
        return (
            f"Explain the results of CRADLE study {study_id}{cat} to a manager "
            "who is not an LCA expert.\n"
            "1. Call overview, then hotspots, top_activities and uncertainty"
            f"{' with this category' if category else ''}.\n"
            "2. Say the total per functional unit and its 95% range, the stage and the "
            "few activities that matter most, each with its share.\n"
            "3. Explain any term the reader may not know in one short sentence "
            "(functional unit, emission factor); call methodology if you need the definition.\n"
            "Keep it under 200 words. Quote only numbers the tools returned, with their units."
        )

    @server.prompt(
        title="Compare factor choices for one activity",
        description="How much one activity's result depends on which emission factor is chosen.",
    )
    def compare_factor_choice(study_id: int, activity_id: int) -> str:
        return (
            f"In CRADLE study {study_id}, look at activity {activity_id}.\n"
            "1. Call activity_details, then sensitivity with this activity_id.\n"
            "2. Show the chosen factor and the agent's other suggestions in a small table: "
            "factor, unit, the study total with it, change in %.\n"
            "3. Say whether the choice matters for the study's conclusion; this is a what-if "
            "only, nothing in CRADLE is changed.\n"
            "Quote only numbers the tools returned."
        )

    # ---- completion：客户端填 study_id 时列出已有研究（按输入的开头过滤） ----
    @server.completion()
    async def complete(ref, argument, context) -> Completion | None:
        if not isinstance(ref, (ResourceTemplateReference, PromptReference)):
            return None
        if argument.name == "study_id":
            options = [str(s["study_id"]) for s in studies()]
        elif argument.name == "doc":
            options = list(docs)
        else:
            return None
        values = [v for v in options if v.startswith(argument.value)]
        return Completion(
            values=values[:100], total=len(values), has_more=len(values) > 100
        )

    @server.tool(annotations=READ_ONLY, description=describe("methodology"))
    def methodology(question: str) -> dict:
        """12/14：方法说明不属于某个研究，不要 study_id。"""
        try:
            return TOOLS["methodology"].run(
                Context(None, None, None), {"question": question}
            )  # type: ignore[arg-type]
        except ToolError as e:
            raise McpToolError(str(e)) from e

    return server


if __name__ == "__main__":
    create_server().run()  # stdio：客户端启动这个进程，通过标准输入 / 输出说话
