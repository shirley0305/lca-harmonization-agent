"""MCP server 的 HTTP 方式（12/26，给 Dify、Java 服务等用网址连的客户端）：真的开一个本机端口、走真正的协议。"""

import asyncio
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from mcp import Client
from sqlalchemy.orm import Session

from app.mcp_server import create_server, http_app, main

INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "t", "version": "1"},
    },
}
# 不用系统代理设置：请求只发给本机
http = httpx.Client(trust_env=False)
HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def serve():
    """在后台线程里跑一个 uvicorn，返回它的地址；测试完关掉。"""
    servers = []

    def start(app) -> str:
        port = free_port()
        server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
        )
        threading.Thread(target=server.run, daemon=True).start()
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        servers.append(server)
        return f"http://127.0.0.1:{port}/mcp"

    yield start
    for s in servers:
        s.should_exit = True


def test_a_client_lists_and_calls_tools_over_http(serve):
    url = serve(http_app(create_server(lambda: Session()), "127.0.0.1", None))

    async def go():
        async with Client(url) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            notes = await client.call_tool(
                "methodology", {"question": "uncertainty range"}
            )
            return names, notes

    names, notes = asyncio.run(go())
    assert {"list_studies", "hotspots", "what_if", "methodology"} <= names
    assert not notes.is_error and "Uncertainty" in notes.content[0].text


def test_a_token_is_needed_and_checked(serve):
    url = serve(http_app(create_server(lambda: Session()), "127.0.0.1", "s3cret"))
    assert http.post(url, json=INIT, headers=HEADERS).status_code == 401
    wrong = {**HEADERS, "Authorization": "Bearer nope"}
    assert http.post(url, json=INIT, headers=wrong).status_code == 401
    ok = http.post(
        url, json=INIT, headers={**HEADERS, "Authorization": "Bearer s3cret"}
    )
    assert ok.status_code == 200


def test_unknown_host_names_are_refused(serve):
    url = serve(
        http_app(
            create_server(lambda: Session()),
            "127.0.0.1",
            None,
            ["host.docker.internal"],
        )
    )
    evil = http.post(url, json=INIT, headers={**HEADERS, "Host": "evil.example:80"})
    assert evil.status_code in (400, 403, 421)
    docker = http.post(
        url, json=INIT, headers={**HEADERS, "Host": "host.docker.internal:8765"}
    )
    assert docker.status_code == 200


def test_listening_beyond_this_computer_needs_a_token(monkeypatch):
    monkeypatch.delenv("MCP_TOKEN", raising=False)
    with pytest.raises(SystemExit, match="MCP_TOKEN"):
        main(["--http", "--host", "0.0.0.0"])
