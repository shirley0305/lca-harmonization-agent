# CRADLE MCP client in Java

A small Java 21 program that talks to CRADLE's [MCP server](../../backend/app/mcp_server.py) over Streamable HTTP and builds a ranked reduction plan for a study: it reads the largest hotspot categories and tests "use X% less" of each with CRADLE's `what_if` tool. No LLM decides anything; every number comes from CRADLE's calculation.

It uses the JDK only (`java.net.http`, plus a small JSON reader in [`Json.java`](src/main/java/sg/cradle/mcp/Json.java)), so it builds with `javac` and needs no downloads. The MCP part is in [`McpClient.java`](src/main/java/sg/cradle/mcp/McpClient.java): JSON-RPC 2.0 over HTTP POST, answers as JSON or as a Server-Sent Events stream, the `Mcp-Session-Id` header after `initialize`, and an optional bearer token.

## Run it

```bash
# 1. CRADLE's MCP server in HTTP mode (from the repository root; listens on 127.0.0.1 only)
uv run --directory backend python -m app.mcp_server --http

# 2. In another terminal (needs a JDK 21, e.g. brew install openjdk@21)
cd java/cradle-mcp-client
javac --release 21 -d out $(find src/main -name '*.java')
java -cp out sg.cradle.mcp.ReductionPlan --study 1 --percent 20 --top 3
```

Output (sample study from `scripts/make_mcp_sample_db.py`, fictional data):

```
Study D1: 0.6889 kg CO2-eq per functional unit now
Each measure: use 20% less, tested alone with CRADLE's what_if

Category                     Stage             Share       Saving     Change
Electricity                  Operations        73.2%       0.1009     -14.6%
Transport                    Operations        20.8%       0.0286      -4.2%
Materials and equipment      Operations         5.6%     0.008302      -1.2%
```

If the server was started with `MCP_TOKEN` set, set the same variable for the client.

## Tests

`src/test/java/sg/cradle/mcp/Tests.java` needs no test framework. Unit tests always run; with `CRADLE_MCP_URL` set they also run against a live server. CI (job "Java MCP client") starts the MCP server with a token on a fictional sample database and runs them all:

```bash
javac -Xlint:all -Werror --release 21 -d out $(find src -name '*.java')
CRADLE_MCP_URL=http://127.0.0.1:8765/mcp java -cp out sg.cradle.mcp.Tests
```

A Spring AI version (Spring Boot + the Spring AI MCP client) would replace `McpClient` with the framework's client; it needs Maven and was left for later.
