# Sazón Abroad evaluation archive

These benchmarks document the local ingredient catalog and Ollama workflows that preceded web-backed ingredient lookup. Their results describe the frozen test sets and model configurations used at the time.

## Local ingredient catalog

The final benchmark compared three methods on 36 held-out queries. The top result was scored on 32 answerable queries, contextual accuracy on 18 queries, and adjustment coverage on 8 cases that required a cooking adjustment.

| Method | Correct top result | Contextual accuracy | Adjustments covered |
| --- | ---: | ---: | ---: |
| Exact name pairs, base catalog | 3/32 | 0/18 | 0/8 |
| BM25 with culinary context, base catalog | 17/32 | 7/18 | 0/8 |
| BM25 with culinary context, expanded catalog | 30/32 | 15/18 | 5/8 |

The frozen catalogs and labels are available in the [catalog snapshot](../data/evaluation_snapshot.json), [final queries](../data/evaluation_final.csv), and [development queries](../data/evaluation.csv). See the [methodology](methodology.md) for scoring details.

## Local Ollama

The recorded run used `gemma3:4b` and prompt `culinary-v11`. Each variant ran 50 queries, and the evaluation also checked extraction and quantities on five recipes.

| Variant | Valid responses | Provisional name matches | Median latency | 95th-percentile latency |
| --- | ---: | ---: | ---: | ---: |
| Local model with catalog references | 50/50 | 28/30 | 6.49 s | 27.11 s |
| Local model alone | 49/50 | 18/30 | 1.07 s | 17.78 s |

Culinary review remained pending. The name-match scores capture preliminary agreement on ingredient terms. The [saved report](local-ai-results.json) contains individual outputs and timing, and the [validation notes](validacion-final.md) document errors and test conditions.

## Run the benchmarks

From the repository root, run the frozen catalog benchmark and the regression suite in the project’s Python environment.

```text
python evaluation.py --final
python -m unittest discover -s tests
```

With Ollama running, use a separate output path to run the local AI comparison with your current model and settings.

```text
python -X utf8 scripts/evaluate_local_ai.py --translate-recipes --output .runtime/local-ai-rerun.json
```
