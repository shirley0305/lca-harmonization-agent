package sg.cradle.mcp;

import java.net.URI;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * A small Java service on top of CRADLE's MCP server: for one study, test "use X% less" of each of the largest
 * hotspot categories with CRADLE's what_if tool and print the measures ranked by saving.
 *
 * <p>It does the same job as the {@code cradle-reduction-plan} Agent Skill, but as plain code: no LLM decides
 * anything here, every number comes from CRADLE's calculation over MCP. Run the server first:
 * {@code uv run --directory backend python -m app.mcp_server --http}.
 *
 * <pre>
 * java -cp out sg.cradle.mcp.ReductionPlan [--url http://127.0.0.1:8765/mcp] [--study 1] [--percent 20] [--top 3]
 * </pre>
 * The token, when the server needs one, comes from the MCP_TOKEN environment variable.
 */
public final class ReductionPlan {
    /** One tested measure. */
    public record Measure(String category, String stage, double share, double saving, double totalAfter, String change) {}

    /** The plan for one study: the current total and the measures, largest saving first. */
    public record Plan(String study, String unit, double total, double percent, List<Measure> measures) {}

    private ReductionPlan() {}

    public static Plan build(McpClient client, Long studyId, double percent, int top) throws Exception {
        client.initialize();
        long id = studyId != null ? studyId : firstStudy(client);
        String study = String.valueOf(client.callTool("overview", Map.of("study_id", id)).get("study"));
        Map<String, Object> hotspots = client.callTool("hotspots", Map.of("study_id", id));
        String unit = String.valueOf(hotspots.get("unit"));
        double total = number(hotspots.get("total_per_functional_unit"));

        List<Measure> measures = new ArrayList<>();
        for (Object h : Json.array(hotspots.get("tier1_hotspots"))) {
            if (measures.size() >= top) {
                break;
            }
            Map<String, Object> spot = Json.object(h);
            String category = String.valueOf(spot.get("category"));
            Map<String, Object> args = new LinkedHashMap<>();
            args.put("study_id", id);
            args.put("target_category", category);
            args.put("reduce_percent", percent);
            Map<String, Object> result = Json.object(client.callTool("what_if", args).get("what_if"));
            measures.add(new Measure(
                    category,
                    String.valueOf(spot.get("stage")),
                    percentValue(spot.get("share")),
                    -number(result.get("change_in_total_amount")),
                    number(result.get("total_per_functional_unit_after")),
                    String.valueOf(result.get("change_in_total"))));
        }
        measures.sort(Comparator.comparingDouble(Measure::saving).reversed());
        return new Plan(study, unit, total, percent, measures);
    }

    private static long firstStudy(McpClient client) throws Exception {
        List<Object> studies = Json.array(client.callTool("list_studies", Map.of()).get("studies"));
        if (studies.isEmpty()) {
            throw new McpClient.McpException("CRADLE has no studies yet");
        }
        return ((Number) Json.object(studies.get(0)).get("study_id")).longValue();
    }

    static double number(Object v) {
        if (v instanceof Number n) {
            return n.doubleValue();
        }
        throw new McpClient.McpException("expected a number, got " + v);
    }

    /** CRADLE writes shares as text, e.g. "73.2%". */
    static double percentValue(Object v) {
        String s = String.valueOf(v).trim();
        return Double.parseDouble(s.endsWith("%") ? s.substring(0, s.length() - 1) : s);
    }

    public static String format(Plan plan) {
        StringBuilder b = new StringBuilder();
        b.append(String.format("Study %s: %s %s now%n", plan.study(), trim(plan.total()), plan.unit()));
        b.append(String.format("Each measure: use %s%% less, tested alone with CRADLE's what_if%n%n", trim(plan.percent())));
        b.append(String.format("%-28s %-14s %8s %12s %10s%n", "Category", "Stage", "Share", "Saving", "Change"));
        for (Measure m : plan.measures()) {
            b.append(String.format("%-28s %-14s %7s%% %12s %10s%n",
                    m.category(), m.stage(), trim(m.share()), trim(m.saving()), m.change()));
        }
        b.append(String.format("%nSavings overlap, so do not add them up; combine measures on the Results > Scenarios page.%n"));
        return b.toString();
    }

    private static String trim(double v) {
        return new java.math.BigDecimal(v).round(new java.math.MathContext(4)).stripTrailingZeros().toPlainString();
    }

    public static void main(String[] args) throws Exception {
        String url = "http://127.0.0.1:8765/mcp";
        Long study = null;
        double percent = 20;
        int top = 3;
        for (int k = 0; k < args.length; k++) {
            switch (args[k]) {
                case "--url" -> url = args[++k];
                case "--study" -> study = Long.parseLong(args[++k]);
                case "--percent" -> percent = Double.parseDouble(args[++k]);
                case "--top" -> top = Integer.parseInt(args[++k]);
                default -> {
                    System.err.println("Unknown option " + args[k]);
                    System.exit(2);
                }
            }
        }
        try (McpClient client = new McpClient(URI.create(url), System.getenv("MCP_TOKEN"))) {
            System.out.print(format(build(client, study, percent, top)));
        }
    }
}
