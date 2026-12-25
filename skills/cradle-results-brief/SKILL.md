---
name: cradle-results-brief
description: Write a one-page results brief for one CRADLE LCA study (total per functional unit, 95% range, hotspots, GHG scopes, what is not counted) and check every number in it against CRADLE's tool results. Use when someone asks for a summary, brief, write-up or slide text of a study's results.
---

# Results brief for a CRADLE study

The brief is for a reader who is not an LCA expert. It must be short and every number must be traceable to a CRADLE tool result — a bundled script checks this before you hand the brief over.

## Steps

1. **Find the study** with `list_studies`; call `overview`.
2. **Collect the results** (default impact category: climate change, usually GWP100):
   - `hotspots` and `top_activities`
   - `uncertainty` (95% range)
   - `ghg_scopes`
   - `completeness` (what is left out of the result, and why)

   Save every tool result you use, as returned, into one JSON file — a list of the results — for example `tool_results.json`.
3. **Write the brief** with the structure in [references/brief-template.md](references/brief-template.md). Keep it under 350 words.
4. **Check the numbers.** Run:

   ```bash
   python scripts/check_numbers.py brief.md tool_results.json
   ```

   It lists every number in the brief that does not appear in the tool results (allowing for rounding and for shares written as percentages). Fix or remove each one, then run it again until it reports none. Do not hand over a brief that fails the check.
5. **Method terms.** If the brief explains a method (functional unit, 95% range, GHG scopes), call `methodology` and keep the explanation consistent with what it returns.

## Rules

- Totals are per functional unit; always say the functional unit once, near the top.
- Give the 95% range next to the total, never the total alone.
- If `completeness` reports activities left out or factors still waiting for review, the brief must say so in its first section — the numbers are not final.
- Do not compare with other studies or industry averages: CRADLE's tools do not return them.
