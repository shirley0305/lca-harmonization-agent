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
    C --> D[④ Interpretation<br/>hotspots, sensitivity,<br/>uncertainty, GHG scopes]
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

**Retrieval experiment:** I compared keyword (BM25), dense (bge-small-en-v1.5) and hybrid (RRF) retrieval with the same candidate budget. With the LLM query rewriting, BM25 gave the highest recall (89.5% vs 81.2% for hybrid), so the simpler approach was kept. A control group showed that an apparent gain from adding dense results came only from the larger candidate budget.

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
- **Impact assessment:** factor matching agent, match-and-review page with bulk accept, manual factor entry (from a review row or the factor library), correction memory, allocation of company-wide totals (e.g. by man-days), multi-indicator calculation (GWP100, CED, ReCiPe 2016)
- **Interpretation:** hotspots by stage and category, top contributors, completeness checks, sensitivity analysis (swap in the agent's other candidates), Monte Carlo uncertainty (95% range), data quality scoring, GHG Protocol scopes
- **Question answering:** an agent with native function calling picks from 12 analysis tools to answer questions about a study, streams its look-ups and answer over Server-Sent Events, and takes follow-up questions (up to 10 turns); every number in an answer is checked against the tool results, and numbers that cannot be traced are answered again or flagged; asked to accept suggestions, the agent can only **propose** (a signed, expiring list of the exact rows), and nothing changes until the researcher reviews the rows and clicks Confirm (each row is re-checked for changes since the proposal, written to the audit log, and can be undone)
- **Method notes (RAG):** questions about how CRADLE calculates or decides something are answered from [`docs/methodology/`](docs/methodology) (40 sections), retrieved with BM25 and optional local embeddings (bge-small via fastembed, merged with reciprocal rank fusion); the answer names the sections it used
- **MCP server:** uses all three [Model Context Protocol](https://modelcontextprotocol.io) primitives, so MCP clients such as Claude Desktop can work with studies: 14 read-only **tools** (the model decides when to call them), **resources** the user can attach (a study summary, each method note in full) and **prompts** as ready-made tasks (check a study, explain its results, compare factor choices), with argument completion for study ids
- **Accounts:** researcher, reviewer and administrator roles, password reset by email, audit log
- **Export:** Excel and JSON with the activity table, impact results, summary and audit log

## Engineering

- **Tests:** 721 automated tests: 553 backend (96% coverage), 164 frontend and 4 browser end-to-end tests (Playwright)
- **CI:** linting, tests, coverage, security scanning (dependencies, code, container images), Docker smoke test and browser tests on every pull request
- **CD:** every merge to `main` is deployed to AWS automatically through GitHub Actions → OIDC → SSM, with no stored cloud keys and no SSH port
- **Operations:** health and security-header checks after each deployment, database backups with a restore check, daily disk snapshots
- **LLM observability:** every LLM call is traced (step, model, tokens, latency, prompt fingerprint, request and response) with a report script; an evaluation regression check compares accuracy with a stored baseline after any change to retrieval or prompts; the question-answering agent has its own 20-question evaluation on two studies, including follow-ups, method questions and four prompt-injection cases (instructions hidden in an activity name, a stage name and a researcher-added factor name, and a request for the system prompt), checking the right tools, expected facts and sources, and that every number is traceable to a tool result, with tokens and latency per answer (12/2026, DeepSeek: about 4,700–7,700 tokens and 1.5–2.5 s median per answer, up to about 11,500 tokens and 3.6 s at p95); a second model judges the open answers (see Results); the same traces can also be exported over OpenTelemetry (OTLP, GenAI semantic conventions) to Jaeger, Langfuse or Grafana, with one trace per agent run or question showing each LLM call and tool call in order (off by default; prompt text is sent only when explicitly enabled)
- **Load and security testing:** 20 concurrent users with 0 errors and p95 under 400 ms; OWASP ZAP baseline scan with 0 failures
- **LLM cost protection:** endpoints that call the language model are rate-limited per user (by default 60 questions and 20 agent runs per hour, set in `.env`); over the limit the API returns 429 with how long to wait

## Tech stack

Python 3.12 · FastAPI · SQLAlchemy + Alembic · LangGraph · OpenAI-compatible LLM API (DeepSeek by default) · React 19 + TypeScript + Vite + Ant Design · PostgreSQL · Docker · GitHub Actions · AWS (EC2, SSM) · pytest · Vitest · Playwright · Locust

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
