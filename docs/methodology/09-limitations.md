# Known limitations

## Accuracy of factor suggestions
Matching accuracy was measured on activities from expert LCA studies. Some ranking rules and examples were written after looking at the same expert data, so the measured accuracy is likely optimistic and should be confirmed on studies that were not used during development. Many remaining errors come from experts choosing differently for the same kind of activity.

## Correction memory evaluation
The gain from correction memory was measured with past choices from the same expert, whose conventions are consistent. In real use, the memory comes from each researcher's own corrections, so the gain may be smaller.

## Scope of the method
CRADLE does attributional, linear LCA of the foreground system with pre-computed background factors. It does not do consequential modelling, life cycle costing, or a general matrix-based LCA engine. Migration of factors between ecoinvent versions is not implemented.

## Factor coverage beyond climate change
Only ecoinvent factors have values for impact categories other than climate change. Studies that rely on Singapore or literature factors therefore have low coverage for energy, water and the other categories.
