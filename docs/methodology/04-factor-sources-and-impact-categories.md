# Factor sources and impact categories

## Factor sources
The factor library combines several sources. ecoinvent: commercial life cycle inventory datasets with results for many impact categories. SEFR: the Singapore emission factors registry, with climate change values only. Literature: factors taken from published studies, with the reference product noted. Expert-derived: combined or weighted factors that an LCA expert already calculated as one named value, stored as an ordinary factor with a note on how it was derived. Researcher-entered: factors added on the Match & review page or the Emission factors page, each with a required source.

## Licensing of ecoinvent data
ecoinvent is licensed data. It is used only on the researcher's own machine and for internal demonstrations. Public demonstrations, screenshots, reports and the cloud deployment load only the public sources (SEFR and literature factors). Because the factor library is split by source, the system runs the same way with either library.

## Impact categories
The default category is climate change as GWP100 (kg CO2-eq), the indicator the experts use. Cumulative energy demand and water use are also available, and the other ReCiPe 2016 midpoint categories can be selected in Goal and Scope. SEFR, literature and researcher-entered factors only have a climate change value, so for other categories those flows are reported as not covered.

## Coverage
For every impact category, CRADLE reports coverage: the share of flows that have a value. A flow without a value is never counted as zero; it is listed with its reason, so a low coverage is visible rather than hidden in a smaller total.
