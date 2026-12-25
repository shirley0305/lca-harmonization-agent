package sg.cradle.mcp;

import java.net.URI;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * Tests without a test framework (so they run with plain javac / java, no downloads).
 * Unit tests always run; the integration test runs when CRADLE_MCP_URL points at a running CRADLE MCP server
 * with the sample study (scripts/make_mcp_sample_db.py), as in CI.
 */
public final class Tests {
    private static final List<String> failures = new ArrayList<>();
    private static int passed;

    interface Body {
        void run() throws Exception;
    }

    private static void test(String name, Body body) {
        try {
            body.run();
            passed++;
            System.out.println("ok   " + name);
        } catch (Throwable t) {
            failures.add(name + ": " + t);
            System.out.println("FAIL " + name + ": " + t);
        }
    }

    private static void check(boolean ok, String what) {
        if (!ok) {
            throw new AssertionError(what);
        }
    }

    public static void main(String[] args) {
        test("json reads nested values", () -> {
            Map<String, Object> m = Json.object(Json.parse(
                    "{\"a\": [1, 2.5, \"x\\n\\u00e9\"], \"b\": {\"t\": true, \"n\": null}, \"c\": -3e2}"));
            List<Object> a = Json.array(m.get("a"));
            check(a.get(0).equals(1L) && a.get(1).equals(2.5) && a.get(2).equals("x\né"), "array " + a);
            check(Json.object(m.get("b")).get("t").equals(true) && Json.object(m.get("b")).get("n") == null, "object");
            check(m.get("c").equals(-300.0), "exponent");
        });
        test("json round trip", () -> {
            String text = Json.write(Map.of("q", "say \"hi\"\t", "n", List.of(1, 2)));
            check(Json.object(Json.parse(text)).get("q").equals("say \"hi\"\t"), text);
        });
        test("json rejects bad input", () -> {
            for (String bad : new String[] {"{\"a\" 1}", "[1,", "tru", "{} x"}) {
                try {
                    Json.parse(bad);
                    throw new AssertionError("accepted " + bad);
                } catch (IllegalArgumentException expected) {
                    // fine
                }
            }
        });
        test("reply found in an event stream", () -> {
            String body = "event: message\ndata: {\"jsonrpc\":\"2.0\",\"method\":\"notifications/progress\"}\n\n"
                    + "event: message\ndata: {\"jsonrpc\":\"2.0\",\"id\":7,\"result\":{\"ok\":1}}\n\n";
            Map<String, Object> reply = McpClient.findReply("text/event-stream", body, 7);
            check(Json.object(reply.get("result")).get("ok").equals(1L), "reply " + reply);
        });
        test("shares written as text become numbers", () -> {
            check(ReductionPlan.percentValue("73.2%") == 73.2, "73.2%");
            check(ReductionPlan.percentValue("5") == 5.0, "5");
        });

        String url = System.getenv("CRADLE_MCP_URL");
        if (url != null && !url.isEmpty()) {
            String token = System.getenv("MCP_TOKEN");
            test("integration: the plan comes from CRADLE's what_if", () -> {
                try (McpClient client = new McpClient(URI.create(url), token)) {
                    ReductionPlan.Plan plan = ReductionPlan.build(client, null, 20, 3);
                    check(plan.measures().size() == 3, "three measures");
                    ReductionPlan.Measure first = plan.measures().get(0);
                    // sample study: electricity is 73% of the total; using 20% less saves about 0.1 of 0.689
                    check(first.category().equals("Electricity"), "largest saving " + first);
                    check(Math.abs(first.saving() - 0.1009) < 0.001, "saving " + first.saving());
                    check(Math.abs(plan.total() - 0.6889) < 0.0001, "total " + plan.total());
                    System.out.print(ReductionPlan.format(plan));
                }
            });
            test("integration: tool errors come back as McpException", () -> {
                try (McpClient client = new McpClient(URI.create(url), token)) {
                    client.initialize();
                    check(client.listTools().contains("what_if"), "what_if offered");
                    try {
                        client.callTool("overview", Map.of("study_id", 999));
                        throw new AssertionError("no error for a missing study");
                    } catch (McpClient.McpException expected) {
                        check(expected.getMessage().startsWith("overview"), expected.getMessage());
                    }
                }
            });
            if (token != null && !token.isEmpty()) {
                test("integration: a wrong token is refused", () -> {
                    try (McpClient client = new McpClient(URI.create(url), "wrong")) {
                        client.initialize();
                        throw new AssertionError("wrong token accepted");
                    } catch (McpClient.McpException expected) {
                        check(expected.getMessage().contains("401"), expected.getMessage());
                    }
                });
            }
        } else {
            System.out.println("skip integration tests (set CRADLE_MCP_URL)");
        }
        System.out.printf("%d passed, %d failed%n", passed, failures.size());
        if (!failures.isEmpty()) {
            System.exit(1);
        }
    }
}
