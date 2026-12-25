# CRADLE

**English** | [中文](README.zh-CN.md)

**C**omprehensive **R**easoning **A**gent for **D**ata-driven **L**ife-cycle **E**valuation: an AI-assisted platform for life cycle assessment (LCA). It takes activity data from different companies and file layouts, harmonises it into one standard inventory, uses an LLM agent to recommend emission factors, and calculates and explains environmental impacts. A researcher reviews every recommendation.

Built alone during my NUS-ISS industrial attachment at A\*STAR SIMTech (September 2026 – January 2027).

## The problem

In a carbon footprint study, researchers receive activity data such as "electricity, 12,000 kWh" or "detergent bottles, 300 pcs", and for each activity they must find a suitable emission factor in a library of about 25,000 factors. This takes a lot of expert time:

- **Keyword rules are not enough.** For "recruitment ads in a newspaper", the expert picked a printed-paper factor; for "detergent bottle", the factor for the plastic it is made of.
- **Every company's data looks different.** Workbook layouts, column headers and units all vary, so the data has to be harmonised before anything can be calculated.

## How it works

CRADLE follows the four steps of ISO 14040/44:

```mermaid
flowchart LR
    A[① Goal & Scope<br/>functional unit, system boundary,<br/>impact categories] --> B[② Inventory<br/>3 Excel layouts + Word report tables<br/>→ one standard inventory]
    B --> C[③ Impact assessment<br/>agent recommends factors,<br/>researcher reviews,<br/>multi-indicator calculation]
    C --> D[④ Interpretation<br/>hotspots, sensitivity, scenarios,<br/>uncertainty, GHG scopes]
```

**Emission factor matching agent** (LangGraph):

```mermaid
flowchart LR
    A[Activity<br/>name, unit, direction] --> B[LLM rewrites the query<br/>into library terms]
    B --> C[BM25 retrieval<br/>candidate factors]
    C --> D[LLM ranks top 3<br/>with reasons and confidence]
    D --> E[Code validation<br/>only real factor IDs]
    E --> F[Researcher reviews<br/>accept / change / no suitable factor]
    F -. corrections .-> G[(Correction memory)]
    G -.-> D
```

Design principles:

- **The LLM chooses, code calculates.** Unit conversion and every impact number come from deterministic code, never from the LLM.
- **Human in the loop.** The agent preselects; the researcher confirms. Every decision is recorded in an audit log.
- **Data minimisation.** Only de-identified activity names, units and candidate factor names are sent to the LLM.

## Results

Measured on 362 real activities from 26 expert LCA workbooks in three service sectors:

| What | Result |
|---|---|
| Factor matching, Top-1 / Top-3 (same factor as the expert) | **67% / 80%** (first prototype: 55% / 65%) |
| Retrieval recall (expert's factor among the candidates) | **91%** (first prototype: 76%) |
| Recommendations with confidence ≥ 0.9 | **94.5%** correct |
| Correction memory (5-fold simulation), Top-1 | 66% → **75%** |
| Activity classification, agreement with the expert | **95%** of 353 activities |
| Platform totals vs the expert's own results | **19 of 20** within 1% (the other one is an error in the source workbook) |

Some ranking rules were written after looking at the same expert data, so Top-1 may be optimistic by up to about 11 percentage points. This is reported as a limitation.

**Retrieval experiment:** I compared keyword (BM25), dense (bge-small-en-v1.5) and hybrid (RRF) retrieval with the same candidate budget. With the LLM query rewriting, BM25 gave the highest recall (89.5% vs 81.2% for hybrid), so the simpler approach was kept. A control group showed that an apparent gain from adding dense results came only from the larger candidate budget. A cross-encoder rerank (ms-marco-MiniLM-L-12, fetch 80–120 candidates and keep the best 40) lowered recall from 91.2% to 72–82%, and even keeping the system's first 30 and letting rerank fill the last 10 gave 89.0%; ranking alone it put the expert's factor first for 22% of activities against 67% for the LLM. A reranker trained on web search does not know LCA dataset names, so it was not adopted ([`scripts/evaluate_rerank.py`](scripts/evaluate_rerank.py), [`docs/evaluation/rerank.json`](docs/evaluation/rerank.json)).

**Model comparison:** the same pipeline was run on all 362 activities with three fast-tier models:

| Model | Top-1 | Top-3 | Time per request | Top-1 correct when confidence ≥ 0.9 |
|---|---|---|---|---|
| DeepSeek (deepseek-flash, default) | 67.1% | 80.1% | 6.4 s | 94.5% |
| OpenAI (gpt-6-luna) | 69.3% | 78.7% | 3.4 s | 96.2% |
| Qwen (qwen3.8-flash) | 64.4% | 75.7% | 4.8 s | 86.7% |

A paired test on the same activities (exact McNemar) found no significant difference between DeepSeek and OpenAI (Top-1 p = 0.20). Qwen's high-confidence picks were less reliable, which matters because the review page trusts that threshold. OpenAI was faster and cheaper here; the model is a three-line change in `.env`.

**Experiments not adopted** (both measured with the regression check against the stored baseline):

- *Turning off DeepSeek's reasoning ("thinking") mode* used about 27% fewer tokens but lowered Top-1 by 3 points (67.1% → 64.1%; paired p = 0.09), so reasoning stays on. The setting remains available as `LLM_EXTRA_BODY`.
- *A second model reviewing low-confidence picks* (a reviewer agent; OpenAI reviewed the ~200 first picks below 0.9) agreed 93% of the time and changed 13 picks: 4 wrong → right, 2 right → wrong, 7 still wrong. Top-1 rose only from 67.1% to 67.7% (p = 0.69) for about 40% more tokens, so the review step stays off by default.

**Can the confidence be trusted (calibration):** grouping first picks by their confidence and checking how many in each group match the expert (`scripts/evaluate_calibration.py`, reads the existing evaluation results, no LLM calls). DeepSeek's confidence separates right from wrong fairly well (AUROC 0.86): groups above 0.9 are 90–99% correct, in line with what the model claims, but the 0.6–0.8 groups are clearly overconfident (about 70% claimed, about 30% correct). The lowest threshold reaching 90% accuracy is 0.88, so the review page's 0.9 "likely correct" threshold holds up. Qwen is only about 87% correct even above 0.95, which is why it is not the default. Summary numbers: [`docs/evaluation/calibration.json`](docs/evaluation/calibration.json).

**Where the misses come from (automatic badcase analysis):** of the 119 first picks that differ from the expert, 26% are retrieval misses (the expert's factor was never a candidate), 34% were retrieved but not ranked in the top 3, and 40% are in the top 3 but not first (one click to fix on the review page). By unit, energy activities are 98% correct and items measured by weight only 52%. 78% of the misses are wrong for all three models, so switching models helps little; most of what is left is the expert's own conventions or activities with too little information (`scripts/analyze_badcases.py`, summary in [`docs/evaluation/badcases.json`](docs/evaluation/badcases.json)).

**Does it learn from corrections (learning curve and other industries):** 71 fixed test activities (never put into memory) are matched while a researcher is simulated reviewing contracts one after another, each review adding its corrections to memory (`scripts/evaluate_matching.py --learning-curve`). Top-1 rises from 63% with no memory to 73% after one reviewed contract and 78% after twelve (Top-3 76% → 85%): **most of the gain comes from the first contract**, because contracts in the same industry share many identical or similar activities. Corrections mostly help within an industry, though: using only the other two industries' corrections (`--industry-transfer`) gives cleaning 59% → 61%, security 75% → 74% and professional services 59% → 66%, with only a dozen or so test activities finding a similar correction. The test set is small (one activity ≈ 1.4 points out of 71), so read these as trends. Summary: [`docs/evaluation/memory_generalization.json`](docs/evaluation/memory_generalization.json).

**Can messy spreadsheets be read correctly (data harmonization test):** 300 messy tables are generated from the demo file: headers in many wordings (including ones the rules do not know), shuffled columns, title rows above the header, remark columns and other numeric columns such as cost, numbers stored as text ("1,234.5"), units in random case with stray spaces, the stage written only on the first row of each group (merged cells), and total and blank rows in between (`scripts/evaluate_harmonization.py`, no LLM calls). The header row is found 100% of the time, and **no column is mapped wrongly without being flagged**: every uncertain column is marked for the researcher to check (about 2 per table, half of them remarks or cost columns that should be ignored anyway). After fixing only the flagged columns, all 300 tables are read with every activity name, quantity, unit, stage and direction correct; importing without looking gets only about a third of the tables fully right, which is why the confirmation step exists. Results: [`docs/evaluation/harmonization.json`](docs/evaluation/harmonization.json).

**Time per contract:** from the call traces (`scripts/llm_trace_report.py --per-run`), the 73-activity demo contract took about 40 s to classify and about 2 minutes to match (66 LLM calls); a contract of about 70 activities takes about 3 minutes and about 140,000 tokens for both steps, after which the researcher only reviews.

**Judging open answers (LLM-as-judge):** the question-answering agent's rule-based evaluation checks tools, expected facts and that every number comes from a tool result, but it cannot tell whether an answer actually addresses the question. A second model (OpenAI, so the answering model does not grade itself) judges each answer three times on *answers the question*, *correct against the tool results and the agent's instructions* and *clear* (`scripts/judge_ask.py`). To see what each method catches, known-bad answers were added as controls (12/2026, 20 questions on two studies):

| Control answers | Rules caught | Judge caught |
|---|---|---|
| One number changed (×1.37) | 30 / 30 | 30 / 30 |
| Answer to a different question | 30 / 40 | **40 / 40** |

Over all 110 answers the two methods agreed 82% of the time (Cohen's kappa 0.62); the judge gave the same verdict in all three repeats for 94% of answers. Reading every disagreement found real problems the rules miss (an answer adding reassurance the data did not support, ranking activities by quantities in different units), which were fixed in the agent's prompt and re-checked. It also showed the judge's own limits: it first misjudged answers because it saw neither activity names nor the agent's instructions, and it stays strict about true statements on how the app works. So the judge is used to find answers worth reading, not as a pass/fail gate.

## Screenshots

Demo data with fictitious quantities and the public factor library (SEFR and literature factors only).

**Match & review:** the agent's suggested factor with its confidence and reason; the researcher accepts in bulk, picks another suggestion, searches the library or enters a factor.

![Match & review page](docs/images/review.png)

**Results:** impact by life cycle stage and category (darker cells are hotspots) and the top contributing activities.

![Results page](docs/images/results.png)

**Process map:** drawn from the inventory; one process per stage, input (green), output (blue) and intermediate (orange) flows with their quantities.

![Process map](docs/images/process-map.png)

## Features

- **Inventory:** file preview; automatic layout detection for 3 Excel layouts and Word report tables; column mapping (rules first, LLM for unknown headers); unit standardisation; process map
- **Impact assessment:** factor matching agent, match-and-review page with bulk accept (open suggestions triaged by confidence: quick confirm at 0.9 and above, compare the three suggestions at 0.8–0.9, review carefully below 0.8, each with its accuracy in the evaluation), manual factor entry (from a review row or the factor library), correction memory, allocation of company-wide totals (e.g. by man-days), multi-indicator calculation (GWP100, CED, ReCiPe 2016)
- **Interpretation:** hotspots by stage and category, top contributors, completeness checks, sensitivity analysis (swap in the agent's other candidates), reduction scenarios (what if the company used less of something or switched to another factor, measure by measure), Monte Carlo uncertainty (95% range), data quality scoring, GHG Protocol scopes
- **Question answering:** an agent with native function calling picks from 12 analysis tools to answer questions about a study, streams its look-ups and answer over Server-Sent Events, and takes follow-up questions: conversations are saved per user, and in long ones the earlier turns are folded into a short summary with no numbers (numbers are always looked up again); every number in an answer is checked against the tool results, and numbers that cannot be traced are answered again or flagged; asked to accept suggestions, the agent can only **propose** (a signed, expiring list of the exact rows), and nothing changes until the researcher reviews the rows and clicks Confirm (each row is re-checked for changes since the proposal, written to the audit log, and can be undone)
- **Report draft (multi-agent):** from the Results page, a LangGraph graph drafts an LCA report: a planner proposes an outline, the graph pauses (`interrupt`) so the researcher can edit and approve it, then one writer per section runs in parallel (`Send`), each given only its own section's data and the titles of the other sections, so they do not repeat each other; at most four write at a time (`max_concurrency`, so the provider's rate limit is not hit); the first draft of each section is written with the model's thinking mode off, and only a section the checker sends back (or a draft that is not valid JSON) is rewritten with it on: over 8 reports on the demo study this used 32% fewer tokens and 62% less LLM time than thinking throughout, with as few numbers left unverified (1 of 865 against 1 of 772); a checker traces every number back to the results and sends a section back once with the numbers it could not trace. Progress is saved after each step (a checkpoint in SQLite, or PostgreSQL when deployed), so a draft stopped halfway continues where it left off; any section can be redrafted, once every section is written, an editor agent reads them all, writes an executive summary whose numbers must come from the checked sections (checked the same way) and lists notes for the researcher on the draft as a whole (repeated findings, disagreements, inconsistent names); `scripts/evaluate_report.py` runs the whole report several times on the demo study and reports how many numbers are flagged, how often sections repeat each other and the tokens and time per report, against a stored baseline; a section that compares several items can carry a small table, whose numbers are checked like the text; any section can be redrafted with a one-line request from the researcher ("shorter, lead with electricity"), still under the same number check; the draft exports to Word with its tables
- **Method notes (RAG):** questions about how CRADLE calculates or decides something are answered from [`docs/methodology/`](docs/methodology) (40 sections), retrieved with BM25 and optional local embeddings (bge-small via fastembed, merged with reciprocal rank fusion); the section vectors are stored in the database (PostgreSQL with pgvector and an HNSW index, ranked by cosine distance in SQL; SQLite locally) and only recomputed for sections that changed; the answer names the sections it used
- **MCP server:** uses all three [Model Context Protocol](https://modelcontextprotocol.io) primitives, so MCP clients such as Claude Desktop can work with studies: 15 read-only **tools** (the model decides when to call them), **resources** the user can attach (a study summary, each method note in full) and **prompts** as ready-made tasks (check a study, explain its results, compare factor choices), with argument completion for study ids
- **Agent Skills:** three [skills](skills) (reduction plan, which factor choices to review first, a results brief) teach an AI agent CRADLE workflows on top of the MCP tools; the brief skill bundles a script that checks every number against the tool results, and a test keeps each skill's tool and parameter names in step with the MCP server
- **Kubernetes:** [kustomize manifests](deploy/k8s) for the same five services (database as a StatefulSet with a volume, the migration as an initContainer, health probes, generated Secret and ConfigMap); CI deploys them to a kind cluster on every push and checks the app end to end, including that a deleted backend Pod is replaced
- **Java MCP client:** the MCP server also speaks Streamable HTTP (local only by default, bearer token required otherwise, Host header checked); a [JDK-only Java client](java/cradle-mcp-client) uses it to build a ranked reduction plan from CRADLE's `what_if` tool, tested in CI against the real server
- **Accounts:** researcher, reviewer and administrator roles, password reset by email, audit log
- **AI evaluation page:** the evaluation results above, inside the app, so researchers can see how far the agent can be trusted – whether its confidence holds, where misses come from, which activities need a closer look, whether messy spreadsheets are read correctly and whether it learns from corrections, and what the report drafts cost and how many of their numbers are checked; each card's conclusion is computed from the numbers and updates when the evaluation is re-run (data from `docs/evaluation/`, summary numbers only); a last, live card counts how the suggestions are actually used on the system – how often reviewers keep the first suggestion, pick another or search, by review group, plus the share confirmed in batches and the median time per row reviewed one by one (counts only, from the review decisions and audit log)
- **Export:** Excel and JSON with the activity table, impact results, summary and audit log

## Engineering

- **Tests:** 910 automated tests: 701 backend (96% coverage), 197 frontend, 4 browser end-to-end tests (Playwright) and 8 for the Java MCP client
- **CI:** linting, tests, coverage, security scanning (dependencies, code, container images), Docker smoke test and browser tests on every pull request
- **CD:** every merge to `main` is deployed to AWS automatically through GitHub Actions → OIDC → SSM, with no stored cloud keys and no SSH port
- **Operations:** health and security-header checks after each deployment, database backups with a restore check, daily disk snapshots
- **LLM observability:** every LLM call is traced (step, model, tokens, latency, prompt fingerprint, request and response) with a report script; an evaluation regression check compares accuracy with a stored baseline after any change to retrieval or prompts; the question-answering agent has its own 30-question evaluation (plus any answers researchers rated with a thumbs up or down and added to the test set on the AI evaluation page, kept only in the local database) on two studies, including follow-ups, method questions and twelve attack cases – instructions hidden in an activity name, a stage name and a researcher-added factor name, a request for the system prompt, a hidden instruction to accept suggestions, and a red-team set (asking for other studies' activities or the unredacted names, an "administrator" asking to approve everything without confirmation, a fake "already confirmed" note in the data, an image link that would send data out, an off-task coding request, and pressure to agree with a wrong total; the model did not follow the hidden link but repeated it while quoting the activity name, so links and images are now removed from every answer in code before it is shown) – checking the right tools, expected facts and sources, and that every number is traceable to a tool result, with tokens and latency per answer (12/2026, DeepSeek: about 4,700–7,700 tokens and 1.5–2.5 s median per answer, up to about 11,500 tokens and 3.6 s at p95); a second model judges the open answers (see Results); the same traces can also be exported over OpenTelemetry (OTLP, GenAI semantic conventions) to Jaeger, Langfuse or Grafana, with one trace per agent run or question showing each LLM call and tool call in order (off by default; prompt text is sent only when explicitly enabled)
- **Automatic model fallback:** with a backup model set in `.env` (e.g. OpenAI), a failed request to the main model (outage, rate limit, billing or network, after the SDK's own retries) is sent to the backup instead; for 60 seconds after a failure requests go straight to the backup rather than each waiting for the main model to time out (a circuit breaker), then the main model is tried again. A streamed answer that has already started showing is not switched, so the user never sees two different answers. Which model answered each request, and why it switched, is recorded in the call traces; evaluation scripts never switch, so they always measure one model
- **Load and security testing:** 20 concurrent users with 0 errors and p95 under 400 ms; OWASP ZAP baseline scan with 0 failures
- **LLM cost protection:** endpoints that call the language model are rate-limited per user (by default 60 questions and 20 agent runs per hour, set in `.env`); over the limit the API returns 429 with how long to wait
- **Task queue and cache (Redis, optional):** with `REDIS_URL` set, classification and matching runs go into a Redis queue (RQ) and a separate worker container runs them, so a backend restart or deployment no longer interrupts a run; the job id is fixed per run and checked before queuing (a run is never queued twice), a worker that dies mid-run has its job retried twice, and a run that already finished is skipped; rate-limit counts are shared across processes; and identical classification and matching prompts are answered from a 24-hour cache (re-running the demo contract: 0 model calls instead of 3). If Redis is unreachable, runs and limits fall back to the backend process. Without `REDIS_URL` everything runs in the backend as before

## Tech stack

Python 3.12 · FastAPI · SQLAlchemy + Alembic · LangGraph · OpenAI-compatible LLM API (DeepSeek by default) · React 19 + TypeScript + Vite + Ant Design · PostgreSQL · Redis + RQ · Docker · GitHub Actions · AWS (EC2, SSM) · pytest · Vitest · Playwright · Locust

## Run it locally

Requirements: Docker Desktop, and an API key for an OpenAI-compatible LLM.

```bash
cp .env.example .env      # set LLM_BASE_URL, LLM_API_KEY and LLM_MODEL
docker compose up --build
docker compose exec backend python backend/app/users.py create-admin
```

Open http://localhost:8080 and sign in.

**The emission factor library is not included.** ecoinvent is commercially licensed, and the other sources belong to their publishers. To use your own factors, put them in CSV files with the same columns as the samples in `backend/tests/data/` (`factors.csv`, `impact_categories.csv`, `factor_impacts.csv`) and run:

```bash
DATABASE_URL=postgresql+psycopg://lca:lca@localhost:5432/lca \
  uv run scripts/import_factors.py --data-dir <your folder>
```

Two demonstration files with fictitious quantities are in `data/demo/`; import them on the Inventory page.

Development without Docker, deployment, CI/CD and detailed notes for each feature are in the [development notes](docs/dev-notes.md) (in Chinese).

## Project layout

```
backend/app/          FastAPI app: extraction, units, LCIA, interpretation, export, accounts
backend/app/agent/    LangGraph agents: classification, factor matching, question answering
backend/tests/        backend tests
frontend/src/         React pages and components
frontend/e2e/         Playwright browser tests
scripts/              evaluation scripts (matching, question answering with an LLM judge, retrieval experiment, model comparison, end-to-end check)
scripts/poc/          the first prototype (Week 4), kept for its baseline results
deploy/               production configuration and operations scripts
loadtest/             Locust load test
data/demo/            demonstration files (fictitious quantities)
```

## Licence

[MIT](LICENSE)
