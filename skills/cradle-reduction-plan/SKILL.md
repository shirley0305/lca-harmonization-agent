---
name: cradle-reduction-plan
description: Build a ranked emission reduction plan for one CRADLE LCA study, testing each measure with CRADLE's what_if calculation. Use when someone asks how a company or contract could cut its footprint, which measures save the most, or what would happen if it used less of something.
---

# Reduction plan for a CRADLE study

Every number in the plan must come from a CRADLE tool result. Never estimate a saving yourself: if a tool did not return it, say it was not calculated.

## Steps

1. **Find the study.** Call `list_studies` and pick the study the user means. If more than one could fit, ask which one.
2. **See where the impact is.** Call `overview` (functional unit, impact categories), then `hotspots` and `top_activities` for the impact category the user cares about (default: the climate change category, usually GWP100).
3. **Choose 3–6 candidate measures** from the largest contributors. A measure is "use X% less of a category or one activity". Pick percentages that are realistic for the activity:
   - energy in buildings: 10–30%
   - business travel and commuting: 10–50%
   - consumables and waste: 10–30%

   Do not propose cutting something the study needs to deliver its function (for example, the cleaning chemicals of a cleaning contract) by more than 30% without saying it changes the service.
4. **Test each measure** with `what_if` (`target_category` or `activity_id`, and `reduce_percent`). Record the new total and the saving for each.
5. **Check that the result can be trusted.** Call `completeness` once. If activities are left out of the result, or factors are still waiting for review, say so above the plan: the savings only cover what is counted.
6. **Write the plan** in this order:
   - one sentence with the current total per functional unit
   - a table, largest saving first: measure, category or activity, saving per functional unit, share of the total
   - two or three sentences on what is not covered (flows left out, measures that change the service)

## Rules

- Quote numbers with their unit and per functional unit, exactly as the tool gave them.
- `what_if` tests one measure at a time against today's total. Do not add the savings of several measures together: they can overlap. If the user wants a combined scenario, tell them to build it on the Results → Scenarios page, where measures apply in order.
- If `what_if` skips flows (for example, a unit that cannot be scaled), list them under the table.
- For questions about how CRADLE calculates something, call `methodology` instead of answering from memory.
