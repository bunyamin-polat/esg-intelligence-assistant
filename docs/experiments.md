# Experiments

Every experiment of the project with its decisions, its section of
[`evaluation.md`](evaluation.md) and the MLflow runs it was measured with. Written by
`uv run python -m esg.eval.registry` from
[`eval/experiments.yaml`](../eval/experiments.yaml) and the MLflow store
(`make mlflow` to browse the runs); do not edit by hand.

| Experiment | Area | Question | Chosen | Decisions | MLflow runs |
| --- | --- | --- | --- | --- | --- |
| [E1–E4](evaluation.md#kpi-extraction) | KPI extraction | Method, prompt, model and broken-table fallback | LLM row mapper + code cell reader, prompt v1, PDF fallback, Qwen3.8 27B | D43, D51, D52, D55, D57, D59, D61, D64, D65, D67 | `kpi-extraction` 263 (2026-11-30 – 2026-12-27) |
| [E5–E6b](evaluation.md#retrieval) | Pilot retrieval | Chunking, table representation, retriever and embeddings | Section chunks + table rows + hybrid BM25/embeddings (RRF) | D67, D68, D71 | `retrieval` 158 (2026-12-02 – 2026-12-27) |
| [E7–E10, E15](evaluation.md#entity-extraction) | Entity extraction | Extractor, prompt, reading unit, label merge, entity context | Page-level LLM (ner_llm_v3), eight labels, a second context pass | D43, D44, D69, D72, D73, D74, D76, D77, D79, D80, D85 | `ner` 38 (2026-12-03 – 2026-12-27); `definitions` 1 (2026-12-04 – 2026-12-04) |
| [E11](evaluation.md#summaries) | Summaries | The whole report in one call, or page batches then topics | Page batches then one call per topic (map_reduce) + number check | D86 | `summary` 19 (2026-12-07 – 2026-12-27) |
| [Gold review](evaluation.md#gold-set-review) | Gold sets | Two model families review every hand-checked item | Points that follow the annotation rules accepted | D80 | `gold_review` 4 (2026-12-07 – 2026-12-11) |
| [E12](evaluation.md#models-and-providers-e12) | Models and providers | Local model or an API, and which model family | Qwen3.8 27B through OpenRouter, 8-bit providers | D80, D82 | `kpi-extraction` 263 (2026-11-30 – 2026-12-27); `ner` 38 (2026-12-03 – 2026-12-27); `qa` 101 (2026-12-02 – 2026-12-27) |
| [E13–E13b](evaluation.md#retrieval) | API embeddings and fusion | Embedding model and BM25 weight in the fusion | Voyage 4 large, BM25 weight 0.1 | D83, D84 | `retrieval` 158 (2026-12-02 – 2026-12-27) |
| [E17–E17b](evaluation.md#question-answering) | Questions across reports | A retrieval chain or a LangGraph query graph over the KPI store | Query graph for several reports, the chain for one | D90 | `qa_corpus` 72 (2026-12-11 – 2026-12-27) |
| [E19](evaluation.md#semantic-qa-quality-and-model-tier-e19) | Answer quality and model tier | Claim faithfulness and relevancy by a jury; a smaller model tier | Keep the model tier | D110 | `qa_quality` 11 (2026-12-14 – 2026-12-14) |
| [E20](evaluation.md#stable-kpi-runs-e21) | Stage concurrency | Model calls at once, and per-role timeouts | 4 at once for KPI and entities | D98 | `parallel_calls` 9 (2026-12-12 – 2026-12-13) |
| [E21](evaluation.md#stable-kpi-runs-e21) | KPI stability | Why KPI builds varied between runs | One provider, thinking off | D106 | `kpi-stability` 7 (2026-12-13 – 2026-12-13) |
| [E22](evaluation.md#follow-up-questions-e22) | Follow-up questions | Rewrite a follow-up as a standalone question | qa_followup_v2, later folded into E23 | D107 | `qa-followup` 2 (2026-12-13 – 2026-12-13) |
| [E23](evaluation.md#every-question-understood-first-e23) | Questions understood first | Every question written as the reports can answer it, or found off topic | qa_understand_v4, one provider, thinking off | D108 | `qa-understand` 14 (2026-12-13 – 2026-12-27) |
| [E24](evaluation.md#held-out-kpi-generalization-e24) | Held-out KPI test | Blind test on untouched reports, references by a jury | The mapper generalizes (AMD 28/28, Micron 32/32) | D109 | `kpi-extraction` 263 (2026-11-30 – 2026-12-27) |
| [E25](evaluation.md#multi-report-retrieval-and-reranker-ablation-e25) | Search across 25 reports | Stratification, chunk headers and a reranker at 25 reports | Company- and year-stratified hybrid search | D111, D115 | `retrieval_corpus` 26 (2026-12-14 – 2026-12-17) |
| [E26](evaluation.md#workflow-vs-bounded-tool-calling-agent-e26) | Workflow or agent | Fixed query graph, richer workflow or a bounded tool-calling agent | The fixed graph; the agent was removed later | D112, D116 | `workflow_vs_agent` 8 (2026-12-14 – 2026-12-14) |
| [E27](evaluation.md#ner-stability-and-independent-jury-silver-set-e27) | Entity stability and jury | Repeat variance, and frontier models on a jury silver set | Keep Qwen3.8 27B with thinking low | D113 | `ner_stability` 3 (2026-12-14 – 2026-12-14); `ner_jury` 5 (2026-12-14 – 2026-12-14) |
| [E28](evaluation.md#reranking-the-search-e28) | Reranking | A cross-encoder over the first 30 candidates, hosted or local | Voyage rerank-3 through OpenRouter | D117, D118 | `search` 68 (2026-12-18 – 2026-12-27) |
| [E29](evaluation.md#chunk-size-and-small-to-big-retrieval-e29) | Chunking | Section size and small-to-big retrieval, with the reranker | Keep 380-word sections | D120 | `chunking` 50 (2026-12-18 – 2026-12-18) |
| [E30](evaluation.md#the-vector-store-e30) | Vector store | ChromaDB, LanceDB or Qdrant on the app's vectors | Keep ChromaDB | D121 | none (scored without MLflow) |
| [E31](evaluation.md#summary-call-settings-e31) | Summary call settings | One provider with thinking off and calls at once, against any provider at low | DeepInfra/Wafer, thinking none, 4 at once | D124, D125 | `summary` 19 (2026-12-07 – 2026-12-27) |
| [E32](evaluation.md#prompt-injection-e32) | Prompt injection | Can report text or a question steer the model, with and without a guard | The guarded prompt versions; the summary followed a page without them | D127 | none (scored without MLflow) |
| [E33](evaluation.md#social-and-governance-kpis-e33) | Social and governance KPIs | Which such metrics the reports' tables hold, and does the mapper read them | Injury rate, women in the workforce and on the board, with general reading rules | D148 | `kpi-extraction` 263 (2026-11-30 – 2026-12-27) |
| [E34](evaluation.md#targets-across-reports-e34) | Targets across reports | Does the query graph answer questions about targets better with the database's targets | Targets as facts beside the KPI values | D149 | `qa_corpus` 72 (2026-12-11 – 2026-12-27) |
| [E35](evaluation.md#one-way-for-every-question-e35) | One way for every question | Should questions over one report read the database too | The query graph for every question, passages alone when the database does not answer | D150 | `qa` 101 (2026-12-02 – 2026-12-27) |
| [E36](evaluation.md#seven-kpis-e36) | Seven KPIs | What it costs to keep only the KPIs that can be compared, and how good plain retrieval is today | Seven KPIs and two check metrics; the query graph still leads, by less than in December | D152 | `kpi-extraction` 263 (2026-11-30 – 2026-12-27); `qa_corpus` 72 (2026-12-11 – 2026-12-27) |
| [E37](evaluation.md#values-in-other-forms-e37) | Values in other forms | Which KPI values stand in the reports but were not read, and why | Rows above a table piece, tables that go on over a page, a share computed from numbers of employees | D155 | `kpi-extraction` 263 (2026-11-30 – 2026-12-27) |
| [E38](evaluation.md#bar-charts-e38) | Bar charts | Can code read the values that stand only in a chart, without mixing up its series | Bar charts that print their values, by axis and bar colour; one that is not sure gives nothing | D156 | `kpi-extraction` 263 (2026-11-30 – 2026-12-27) |
| [E39](evaluation.md#three-new-companies-blind-e39) | Three new companies, blind | Do the reading rules hold for companies nobody looked at while writing them | No change yet; the first score and its four causes are recorded | D157 | none (scored without MLflow) |
