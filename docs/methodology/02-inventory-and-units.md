# Inventory and units

## Input formats
The inventory can be imported from three kinds of company spreadsheet: the ISO-style matrix used by LCA experts, an activity-list layout, and a questionnaire-style calculation sheet. Unknown layouts are handled by column mapping: the header row is detected, each column is guessed from its title and content (and, for unknown titles, by a language model that only sees the column titles), and the researcher confirms the mapping before import. Tables in LCA report Word documents can also be read.

## Unit standardisation
On import, every quantity is converted to the unit spelling used in the factor library (for example kwh to kWh, pax-km to person*km). Only the order of magnitude is changed (Wh to kWh, g to kg, MWh to kWh); a quantity is never converted between different kinds of quantity at this stage. Money (USD, SGD) and counts are valid units because some factors are spend-based or per item. Units that are not recognised are not guessed: the standard unit stays empty and the activity is flagged.

## Unit conversion between activity and factor
When the activity and its factor use the same unit, the quantity is used directly. When they measure the same kind of quantity (kWh and MJ, kg and metric ton, litres and cubic metres), CRADLE converts by definition. When they measure different kinds of quantity (litres of diesel to MJ needs a heating value; cubic metres of water to kg needs a density), the researcher must enter the conversion and its source. Until then the flow is marked and left out of the result.

## Quantities worked out from questionnaire answers
For calculation sheets, CRADLE stores how each quantity was derived: the parameters, where each parameter came from (company data, assumption, literature, or not stated) and the formula. A researcher can change a parameter with a written reason; every activity that uses it is recalculated with the original formula and the change is logged. Formulas are evaluated by a small parser written for this purpose, never with eval.

## Automatic data checks
CRADLE flags likely data problems for the researcher instead of fixing them silently: input/output signs written the wrong way round, draft rows, ranges written as estimates, missing or unrecognised units, names that do not fit their unit, duplicate activities in the same process, and energy activities matched to non-energy factors. Each flag can be marked as OK with a note, or reopened.

## Allocation
Some stages record the total of a whole organisation for a period, such as a company's annual electricity. An allocation share (for example contract person-days divided by the company's annual person-days) can be set on such a stage, and every flow in it is multiplied by that share. Stages without a share use 1. The same share is used in results, sensitivity and export.
