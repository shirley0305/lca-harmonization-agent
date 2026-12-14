"""CRADLE 的 MCP server（12/2，求职打磨 ②）：把研究问答 Agent 的工具开放给任何 MCP 客户端（如 Claude Desktop）。

MCP（Model Context Protocol）= AI 应用和外部工具之间的“USB 接口”标准：
工具按统一格式说明自己（名字、参数、用途），任何支持 MCP 的 AI 客户端都能发现并调用，不用为每个客户端各写一套。

这里开放的就是问答 Agent（app/agent/ask.py）的 12 个工具，加一个 list_studies：
- 同一套确定性代码：数字全部来自系统的计算，外面的 LLM 只决定查什么、怎么组织回答
- 只读：没有任何会改数据的工具（标了 readOnlyHint）
- 活动名用脱敏后的名字（和问答 Agent 发给 DeepSeek 的一样）；因子名可能是 ecoinvent 的，
  ecoinvent 只能本地用 → 这个 server 只在研究员自己的电脑上、对本机数据库运行（stdio），不部署到云上

运行（Claude Desktop 等客户端会自动启动它，平时不用手动运行）：
  uv run --directory backend python -m app.mcp_server
"""

from collections.abc import Callable
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError as McpToolError
from mcp.types import ToolAnnotations
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent.ask import TOOLS, Context, ToolError, load_results
from app.db import SessionLocal
from app.models import Activity, Datapoint, Project

INSTRUCTIONS = """CRADLE is a life cycle assessment (LCA) platform. Each study (datapoint) has activity data,
emission factors reviewed by a researcher, and results per functional unit.
Start with list_studies to get a study_id, then overview. Every number comes from CRADLE's own
calculation: quote it with its unit and do not estimate numbers that no tool returned."""

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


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
