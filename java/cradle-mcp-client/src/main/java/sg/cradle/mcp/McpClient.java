package sg.cradle.mcp;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicLong;

/**
 * A minimal MCP client over Streamable HTTP, written against the JDK only.
 *
 * <p>MCP messages are JSON-RPC 2.0. Each request is an HTTP POST to the server's endpoint; the answer comes
 * back either as one JSON body or as a short Server-Sent Events stream. After {@code initialize} the server
 * gives a session id in the {@code Mcp-Session-Id} header, which every later request sends back.
 */
public final class McpClient implements AutoCloseable {
    public static final String PROTOCOL_VERSION = "2025-06-18";

    private final HttpClient http;
    private final URI endpoint;
    private final String token;
    private final AtomicLong ids = new AtomicLong();
    private String sessionId;
    private String protocolVersion = PROTOCOL_VERSION;

    public McpClient(URI endpoint, String token) {
        this.endpoint = endpoint;
        this.token = token;
        // NO_PROXY: CRADLE's MCP server runs on this computer (or in the same Docker / Kubernetes network)
        this.http = HttpClient.newBuilder()
                .proxy(HttpClient.Builder.NO_PROXY)
                .connectTimeout(Duration.ofSeconds(10))
                .build();
    }

    /** Errors the server or a tool reported, as opposed to network problems. */
    public static final class McpException extends RuntimeException {
        private static final long serialVersionUID = 1L;

        public McpException(String message) {
            super(message);
        }
    }

    /** Opens the session: initialize, then the "initialized" notification. Returns the server's info. */
    public Map<String, Object> initialize() throws IOException, InterruptedException {
        Map<String, Object> params = new LinkedHashMap<>();
        params.put("protocolVersion", PROTOCOL_VERSION);
        params.put("capabilities", Map.of());
        params.put("clientInfo", Map.of("name", "cradle-java-client", "version", "0.1.0"));
        Map<String, Object> result = request("initialize", params);
        if (result.get("protocolVersion") instanceof String v) {
            protocolVersion = v;
        }
        notify("notifications/initialized");
        return Json.object(result.get("serverInfo"));
    }

    /** Tool names the server offers. */
    public List<String> listTools() throws IOException, InterruptedException {
        List<String> names = new ArrayList<>();
        for (Object t : Json.array(request("tools/list", Map.of()).get("tools"))) {
            names.add((String) Json.object(t).get("name"));
        }
        return names;
    }

    /**
     * Calls a tool and returns its result. CRADLE's tools answer with one JSON object as text, which is parsed
     * here; a tool error (bad study id, no results yet) becomes an {@link McpException} with CRADLE's message.
     */
    public Map<String, Object> callTool(String name, Map<String, Object> arguments)
            throws IOException, InterruptedException {
        Map<String, Object> result = request("tools/call", Map.of("name", name, "arguments", arguments));
        StringBuilder text = new StringBuilder();
        for (Object c : Json.array(result.getOrDefault("content", List.of()))) {
            Map<String, Object> part = Json.object(c);
            if ("text".equals(part.get("type"))) {
                text.append(part.get("text"));
            }
        }
        if (Boolean.TRUE.equals(result.get("isError"))) {
            throw new McpException(name + ": " + text);
        }
        if (result.get("structuredContent") instanceof Map<?, ?> structured) {
            return Json.object(structured);
        }
        return Json.object(Json.parse(text.toString()));
    }

    private Map<String, Object> request(String method, Object params) throws IOException, InterruptedException {
        long id = ids.incrementAndGet();
        Map<String, Object> message = new LinkedHashMap<>();
        message.put("jsonrpc", "2.0");
        message.put("id", id);
        message.put("method", method);
        message.put("params", params);
        HttpResponse<String> response = post(Json.write(message));
        if (response.statusCode() != 200) {
            throw new McpException(method + ": HTTP " + response.statusCode() + " " + response.body());
        }
        response.headers().firstValue("mcp-session-id").ifPresent(s -> sessionId = s);
        Map<String, Object> reply = findReply(response, id);
        if (reply.get("error") instanceof Map<?, ?> error) {
            throw new McpException(method + ": " + Json.object(error).get("message"));
        }
        return Json.object(reply.get("result"));
    }

    private void notify(String method) throws IOException, InterruptedException {
        HttpResponse<String> response = post(Json.write(Map.of("jsonrpc", "2.0", "method", method)));
        if (response.statusCode() != 202 && response.statusCode() != 200) {
            throw new McpException(method + ": HTTP " + response.statusCode());
        }
    }

    private HttpResponse<String> post(String body) throws IOException, InterruptedException {
        HttpRequest.Builder b = HttpRequest.newBuilder(endpoint)
                .timeout(Duration.ofSeconds(60))
                .header("Content-Type", "application/json")
                .header("Accept", "application/json, text/event-stream")
                .POST(HttpRequest.BodyPublishers.ofString(body));
        headers(b);
        return http.send(b.build(), HttpResponse.BodyHandlers.ofString());
    }

    private void headers(HttpRequest.Builder b) {
        if (token != null && !token.isEmpty()) {
            b.header("Authorization", "Bearer " + token);
        }
        if (sessionId != null) {
            b.header("Mcp-Session-Id", sessionId);
            b.header("MCP-Protocol-Version", protocolVersion);
        }
    }

    /** The JSON-RPC answer with this id, from a JSON body or from the data lines of an event stream. */
    static Map<String, Object> findReply(HttpResponse<String> response, long id) {
        String type = response.headers().firstValue("content-type").orElse("");
        return findReply(type, response.body(), id);
    }

    static Map<String, Object> findReply(String contentType, String body, long id) {
        if (!contentType.startsWith("text/event-stream")) {
            return Json.object(Json.parse(body));
        }
        for (String event : body.split("\\r?\\n\\r?\\n")) {
            StringBuilder data = new StringBuilder();
            for (String line : event.split("\\r?\\n")) {
                if (line.startsWith("data:")) {
                    data.append(line.substring(5).strip());
                }
            }
            if (data.isEmpty()) {
                continue;
            }
            Map<String, Object> message = Json.object(Json.parse(data.toString()));
            if (message.get("id") instanceof Number n && n.longValue() == id) {
                return message;
            }
        }
        throw new McpException("no answer with id " + id + " in the event stream");
    }

    /** Ends the session on the server (DELETE); errors are ignored, the session also times out. */
    @Override
    public void close() {
        if (sessionId == null) {
            return;
        }
        try {
            HttpRequest.Builder b = HttpRequest.newBuilder(endpoint).timeout(Duration.ofSeconds(5)).DELETE();
            headers(b);
            http.send(b.build(), HttpResponse.BodyHandlers.discarding());
        } catch (IOException | InterruptedException e) {
            if (e instanceof InterruptedException) {
                Thread.currentThread().interrupt();
            }
        }
    }
}
