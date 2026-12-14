# Data quality and uncertainty

## Data quality rating (DQR)
Each activity is rated from 1 (best) to 5 (worst) on five dimensions, following the PACT data quality approach used in the expert matrices: technological, temporal, geographical, completeness and reliability. CRADLE suggests scores with rules: geography from the factor's region compared with the study's, time from the difference between the factor's year and the study period, technology from the type of factor (spend-based factors score worse), and reliability from how the activity data was collected (estimates such as commuting surveys score worse). A researcher can change any score with a written reason.

## Study-level data quality
The data quality of the whole study is the average of the flow scores weighted by each flow's share of the selected impact. Flows that are not in the result do not take part. This is the same weighting as in the expert matrices.

## Uncertainty range
Besides the single total, CRADLE reports a 95% range. Each counted flow is treated as lognormally distributed around its calculated value. Its spread comes from its five data quality scores through the ecoinvent pedigree approach: each score maps to an uncertainty factor, and the variances add up together with a small basic uncertainty. A Monte Carlo simulation with 10,000 runs then gives the 2.5th and 97.5th percentiles. The random seed is fixed, so the same data always gives the same range.

## Which flows widen the range
Each flow's contribution to the width of the range is its variance divided by the sum of all variances. This tells the researcher which data point to improve first to narrow the range most.

## Limits of the uncertainty range
The range only covers the uncertainty of the activity data as expressed by data quality scores. The uncertainty of the factors themselves is not in the library and is not included. Flows are treated as independent, so when one factor is used for several flows the range may be too narrow. Missing scores are treated as 3 and counted.
