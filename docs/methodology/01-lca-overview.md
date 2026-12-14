# LCA method overview

## The four ISO 14040/44 phases
A life cycle assessment (LCA) follows four phases defined by ISO 14040 and ISO 14044. CRADLE has one page for each phase. (1) Goal and scope: the study's purpose, functional unit, system boundary, cut-off rules, time period, geography and the impact categories to report. (2) Life cycle inventory (LCI): every input and output flow of the system, brought into one standard table. (3) Life cycle impact assessment (LCIA): each flow is multiplied by an emission factor to get its impact. (4) Interpretation: hotspots, contributions, completeness, sensitivity and uncertainty, so that the result can be trusted and acted on.

## Functional unit and reference flow
The functional unit is what the study compares, for example "one contract-year of security services". Results are always reported per functional unit. The reference flow amount is how much of the inventory corresponds to one functional unit; CRADLE divides the total impact by this amount. If the conversion factor written in an imported file differs from the reference flow set in Goal and Scope, the Results page shows a warning but still calculates.

## System boundary and life cycle stages
The system boundary is written as a list of life cycle stages (for example materials, operation, end of life). Every activity in the inventory belongs to one stage, and stages can contain several processes. Activities whose stage does not match any stage in Goal and Scope keep an empty stage and get a warning, so nothing is silently placed in the wrong stage.

## Foreground and background data
CRADLE models the foreground system: the activities the company controls and reports, such as electricity used, materials bought, waste and commuting. The background system (how the electricity or the materials were produced) is not modelled process by process. It is already folded into each emission factor, which is a pre-computed cradle-to-gate result per unit. This is why the calculation is a linear sum of quantity times factor, and no matrix inversion is needed.

## What the AI does and what code does
Language models are used only for understanding and judgement: recognising columns in a file, classifying activities, and choosing an emission factor from a candidate list. Every number in a result (unit conversion, impact, totals, shares, ranges) is calculated by deterministic code. Each factor choice is reviewed by a researcher before it counts in the result.
