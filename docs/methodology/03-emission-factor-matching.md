# Emission factor matching

## How candidates are found
For each activity, CRADLE first retrieves candidate factors from the library with BM25 keyword search. A language model expands the activity name into a few search phrases (main material, substitute products, vehicle type) to improve recall. Local factors (Singapore SEFR, literature and researcher-entered factors) and ecoinvent datasets are searched separately, each with its own number of places, so that neither source crowds out the other. Generic words are removed from queries and common synonyms are added.

## How the top three are chosen
The language model ranks the candidates and returns up to three suggestions, each with a short reason and a confidence between 0 and 1. It can only choose factor IDs that were in the candidate list; any other ID is rejected by code. If no candidate fits, it says so instead of guessing. The ranking prompt includes Singapore practice, such as using the Singapore grid mix for electricity and incineration for general waste, and preferring generic datasets over brand-specific studies.

## Confidence and the review threshold
A suggestion with confidence below 0.9 is marked for a closer look on the Match & review page. The threshold comes from evaluation against expert choices: suggestions at or above 0.9 were right far more often than those between 0.8 and 0.9. Other reasons for attention are a failed request, no suitable factor, and a unit that differs from the activity without a conversion.

## Researcher review
Nothing counts in the result until a researcher accepts it. The researcher can accept the first suggestion (also in bulk), choose the second or third, search the whole library, enter a new factor with its source, or mark that no suitable factor exists. Every decision is written to the audit log with the factor before and after, the agent's top three at that time, who made it and when.

## Correction memory
When a researcher settles a factor for an activity, CRADLE remembers "this activity and unit to this factor". If the same activity appears again, the remembered factor is placed first with confidence 0.95 and the reason says it comes from an earlier review. For similar activities, the remembered factors are added to the candidates and shown to the model as examples. Only anonymised activity names are stored.

## What is sent to the language model
Data minimisation: for classification and matching, only the anonymised activity name, unit, input or output direction, and candidate factor names, units and regions are sent; company names and quantities are not. The question-answering assistant also sends the results of the tools it calls (for example totals and shares per functional unit), still with anonymised activity names, plus the text of recent questions and answers in the conversation. Matching accuracy is measured with strict hits: the suggestion must be the same factor the expert chose, or a recorded synonym of it.
