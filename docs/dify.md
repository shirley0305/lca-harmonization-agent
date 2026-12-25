# Using CRADLE's tools from Dify (over MCP)

[Dify](https://github.com/langgenius/dify) is an open-source platform for building AI apps and workflows by connecting blocks in a browser. It can use any MCP server's tools, so a Dify agent can answer questions about CRADLE studies with CRADLE's own numbers. This shows the point of MCP: the same server works for Claude Desktop, Claude Code, a Java program and Dify.

Everything here runs on your own computer. Keep it there: tool results can contain ecoinvent factor names, which may only be used locally.

## 1. Start CRADLE's MCP server for Docker

Dify runs in Docker, so it reaches your computer as `host.docker.internal`. Listening beyond 127.0.0.1 needs a token:

```bash
cd ~/Desktop/IA/lca-harmonization-agent
export MCP_TOKEN=$(python3 -c "import secrets; print(secrets.token_urlsafe(24))")
echo "$MCP_TOKEN"        # copy it for step 3
uv run --directory backend python -m app.mcp_server --http --host 0.0.0.0 --allow-host host.docker.internal
```

Leave this terminal open. Requests without the token get 401; Host names other than this computer and `host.docker.internal` are refused.

## 2. Run Dify (Docker Desktop, about 4 GB of memory)

```bash
git clone --depth 1 https://github.com/langgenius/dify.git ~/dify
cd ~/dify/docker
cp .env.example .env
docker compose up -d
```

Open http://localhost/install, create the admin account, then add a model provider under Settings → Model Provider (for example DeepSeek, with your API key).

## 3. Add CRADLE as an MCP server

Tools → MCP → Add MCP Server (HTTP):

| Field | Value |
|---|---|
| Server URL | `http://host.docker.internal:8765/mcp` |
| Name | CRADLE |
| Custom header | `Authorization` = `Bearer <the token from step 1>` |

Dify should list CRADLE's 15 tools (list_studies, overview, hotspots, what_if, methodology and the others).

## 4. Build a small agent

Create an app → Agent (or a Chatflow with an Agent node), give it the CRADLE tools and the model, and use these instructions:

```
You answer questions about life cycle assessment studies in CRADLE.
Start with list_studies to find the study, then overview.
Every number must come from a CRADLE tool result; quote it with its unit and per functional unit.
For "how could we reduce it" questions: call hotspots, pick the 3 largest categories, test each with what_if
(reduce_percent 20), and answer with a table ordered by saving. Savings of separate measures overlap: never add them up.
For questions about how CRADLE calculates something, call methodology.
```

Try: "What are the hotspots of study 1, and what would 20% less electricity save?"

## 5. Stop

`docker compose down` in `~/dify/docker`, and Ctrl+C in the MCP server terminal.
