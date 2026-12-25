---
name: cradle-factor-decisions
description: List the emission factor choices that matter most for one CRADLE LCA study, so an expert reviews those first. Use when someone asks which factor choices to double-check, why the result is uncertain, or where an expert's time is best spent before a study is reported.
---

# Which factor choices matter most

The goal is a short review list: the few factor choices that change the result the most, with the evidence for each. Every number must come from a CRADLE tool result.

## Steps

1. **Find the study** with `list_studies`. Call `overview` for its functional unit and impact categories.
2. **Factor review status.** Call `review_status`: how many factors are accepted, waiting, or have no suitable factor. Low-confidence suggestions that are still waiting go on the list whatever their size.
3. **Sensitivity.** Call `sensitivity` without an `activity_id` to get the activities whose total changes most when the factor is swapped for the agent's other suggestions. For the top 3–5, call `sensitivity` again with that `activity_id` to see each alternative and the new total.
4. **Uncertainty.** Call `uncertainty`: the 95% range of the total and which flows contribute most to its width. A flow that is both sensitive and uncertain is the first to review.
5. **Details.** For each activity on the list, call `activity_details` to get its quantity, unit, stage and current factor.

## Output

A numbered list, most important first. For each item:
- activity (stage), current factor, and its share of the total
- why it matters: the largest change from an alternative factor, and/or its share of the uncertainty range
- what to check, for example "is the grid mix the right country and year?" or "is the waste incinerated or landfilled?"

End with one line: how many factors are still waiting for review in total, and where to review them in CRADLE (Match & review).

## Rules

- Do not recommend a specific alternative factor as correct. Show the options and their effect; the researcher decides.
- Quote numbers with their unit and per functional unit, exactly as returned.
- For how sensitivity or the 95% range is calculated, call `methodology`.
