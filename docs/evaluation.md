# Evaluation

Every method, model and prompt choice in this project is an experiment. Each one has a question, alternatives including a simple baseline, the same gold set for every candidate, and a metric. All runs are logged to MLflow (`make mlflow` to browse). Development sets are used for tuning. A held-out test set is scored once, after the configuration is frozen, so the reported test score is not tuned to it.

## KPI extraction

### Gold sets

| Set | Split | Pages | Values |
| --- | --- | --- | --- |
| NVIDIA FY2025 Sustainability Report | development | 29–32 | 66 |
| Alphabet 2025 Environmental Report, GHG table | development | 90 | 91 |
| Amazon 2025 Sustainability Report, carbon footprint table | held-out test | 46 | 64 |

The gold values were drafted from the PDF text layer, independently of any extractor, and compared with the Docling cells and with the reports' own totals. All 221 values were then checked by hand against the rendered pages, with no corrections (`eval/kpi/*.yaml`).

### Metric

A fact is a metric, a fiscal year and a reporting boundary. A prediction counts as one of the following:
- **correct:** the value in the standard unit equals the gold value;
- **wrong value:** the fact is in the gold set but the value differs;
- **no unit:** the value matches but no known unit was found, so it cannot be compared;
- **extra:** a fact the gold set does not contain.

A gold fact without a prediction is **missing**. Precision, recall and F1 are pooled over the gold files. "Wrong values" are reported separately, because a wrong number is worse than a missing one.

### E1: method

Measured with Qwen3 30B-A3B; the model comparison (E3) is below.

| Method | F1, development | F1, held-out test | Wrong values on test |
| --- | --- | --- | --- |
| Rules: row labels matched to the schema | 0.628 | 0.673 | 0 |
| LLM writes the values (prompt v2) | 0.791 (0.781–0.812 over 3 runs) | 0.311 | 9 |
| **Hybrid: the LLM names the metric of each row, code reads the cell** | **1.000** | **0.844** | **0** |

- **Rules** miss hierarchical rows. On Alphabet's table, "GHGP-aligned" sits under "Category 1: …", and dropping the parenthesis from "Total scope 3 (ambition-based)" made it match "Total Scope 3". That produced 7 silently wrong values on the company's own boundary.
- **LLM writes the values:** the model copies numbers into its answer and adds rows the table does not have (34 extra facts and 9 wrong values on the test table).
- **Hybrid on the test table:** 57 of 64 values are correct, with no wrong value. There are 7 values without a unit, because the intensity is written "grams of CO2e per $ of revenue". There are also 7 extra facts, because the total footprint (Scope 1 + 2 + 3) was read as "Scope 1 and 2, market-based".

### E2: prompt

Prompt v2 ("a part of a metric is not that metric") made the model skip Scope 3 categories as "parts", and its scores were unstable (0.669–0.950 over 3 runs with a fixed seed). Prompt v1 stays.

### E4: tables the parser broke

Some tables come out of the parser without a year header, or with two values merged into one cell. A fallback rebuilds such tables from the PDF's own words. On the development sets it raises F1 from 0.970 to 1.000: 9 values of NVIDIA's water table (p. 32) are recovered.

### Plausibility checks

The checks flag a value and never drop it.
- **Test table:** all 14 errors of the chosen method are flagged, 7 for an unknown unit and 7 for Scope 1 + 2 not matching the reported total. 14 correct values are flagged too: the Scope 1 and Scope 2 of that same broken total.
- **Development sets:** only "large change" fires, 6 times, and each one is a real event. These are NVIDIA's switch to renewable electricity and Alphabet's business travel and commuting during and after the pandemic.

### E3: model

The method is fixed for this experiment: hybrid, prompt v1, one row per metric, PDF fallback, temperature 0, seed 42 and thinking off. Each model runs alone on the development sets.

**Round 1** used only the models already installed:

| Model | F1, development | Alphabet p. 90 | NVIDIA | LLM time |
| --- | --- | --- | --- | --- |
| Qwen3 30B-A3B (mixture of experts, about 3B active) | 1.000 | 1.000 | 1.000 | 89 s |
| Qwen3 4B Instruct | 0.650 | 0.444 | 0.872 | 92 s |

The small model maps no Scope 3 category on Alphabet's table and skips NVIDIA's water and waste tables. gpt-oss 20B could not be loaded by the local Ollama.

**Round 2** compared the newest open models:

The decision rule was fixed before the runs. The best new model replaces the current one if its development F1 is not lower and its LLM time is at most five times higher. The chosen model is then scored once on the test set.

| Model | Type | F1, development | Alphabet p. 90 | NVIDIA | LLM time | Runner |
| --- | --- | --- | --- | --- | --- | --- |
| **Qwen3.8 27B** (August 2026) | dense | **1.000** | 1.000 | 1.000 | 299 s | MLX, 100 % GPU |
| Qwen3.6 35B-A3B (April 2026) | mixture of experts | 0.906 | 1.000 | 0.743 | 99 s | MLX, 100 % GPU |
| Qwen3 30B-A3B (current, run again) | mixture of experts | 1.000 | 1.000 | 1.000 | 90 s | llama.cpp, 100 % GPU |

- **Qwen3.6 35B-A3B** maps none of NVIDIA's energy, waste and water tables (pp. 30–32), so 27 values are missing. It returns no wrong values.
- **Qwen3.8 27B** ties the current model on the development sets and is 3.3 times slower. Both conditions of the rule hold, so it was chosen and scored once on the held-out test set:

| Model | F1, held-out test | Precision | Wrong values | Extra facts | No unit |
| --- | --- | --- | --- | --- | --- |
| Qwen3 30B-A3B | 0.844 | 0.803 | 0 | 7 | 7 |
| **Qwen3.8 27B** | **0.891** | **0.891** | **0** | **0** | 7 |

Qwen3.8 27B does not take Amazon's total footprint (Scope 1 + 2 + 3) for "Scope 1 and 2, market-based". Its 7 remaining errors are the intensity values, whose unit phrasing ("grams of CO2e per $ of revenue") is not in the schema, and the checks flag all 7. On the pilot report, the `kpi` stage now takes 215 s instead of 56 s and returns the same 66 values from the same cells. The KPI model in `configs/models.yaml` is now `qwen3.8:27b`.

### Limitations

- The development sets are at the ceiling (F1 1.000), so they show when a candidate is worse but cannot show when it is better.
- The test set is a single table from one company. Its two weaknesses, unit phrasings and a total-footprint row, call for a second test table rather than tuning.
- All values are as reported by the companies. The gold sets check the extraction, not the reports.
