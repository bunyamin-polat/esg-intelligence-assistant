# How it works

The technical side of the ESG Intelligence Assistant: how a report is built, how a question is
answered, and why each part is the way it is. Every experiment behind these choices is described
in [`evaluation.md`](evaluation.md), and [`experiments.md`](experiments.md) ties each one to its
decisions and MLflow runs.

![Architecture](architecture.png)

## The build pipeline

`make pipeline` runs the stages listed in [`configs/pipeline.yaml`](../configs/pipeline.yaml), each in its own process. A stage starts once the stages it needs are done, so KPI, index, entities and the summary, which all read only the clean report, run at the same time, and the database waits for all four; an upload runs its report the same way. A report that fails at a stage (a broken or scanned PDF, an answer the model never gives) is reported and skipped; the others go on, the database is built from those that succeeded, and the run ends with an error naming the stages that failed. Two runs of the same stage cannot write its files at once. Finished work is skipped: reports already on disk are not downloaded again, and a report is parsed again only when its PDF, the Docling version or the parse options change. The first run downloads Docling's models once; parsing the 40-page pilot report takes under a minute on an Apple M1 Max.

Parsed reports land in `data/processed/`: `docling/` holds Docling's lossless output, `clean/` the kept elements as JSONL (one element per line with its page, bounding box and section), the data figures, and a Markdown view with page markers for reading.

KPIs land in `data/processed/kpi/` (one observation per line, with its source page, table cell and flags) and in the SQLite database `data/db/esg.db`, which the app reads.

For question answering, the `index` stage writes each report's chunks to `data/processed/chunks/` (one chunk per line, with its pages, elements and boxes) and their embeddings to a ChromaDB store in `data/index/`. The embedding model is named in [`configs/models.yaml`](../configs/models.yaml). A report is indexed again only when its clean output, the retrieval settings or the chunking code change.

The pipeline processes the reports listed under `active_docs` in [`params.yaml`](../params.yaml) and those uploaded through the app, so a changed prompt, model or stage reaches both. To run a stage on some reports only, name them:

```bash
uv run python -m esg.parsing.parse --docs amd_fy2025_crr amazon_fy2025_sr
uv run python -m esg.parsing.clean --docs amd_fy2025_crr amazon_fy2025_sr
```

## Models

Every LLM role uses one model, the `llm` line of [`configs/models.yaml`](../configs/models.yaml), by default `openrouter:qwen/qwen3.8-27b`. That line can name:
- **another OpenRouter model**, such as `openrouter:<id>`;
- **a model [Ollama](https://ollama.com) serves on your computer**, offline, such as `ollama:qwen3.8:27b` (about 18 GB);
- **a model on an OpenAI-compatible server of your own** (vLLM, LM Studio, llama.cpp, OpenAI), named `<server>:<model id>`. Add the server under `servers`: its address, and the variable in `.env` that holds its key.

The embedding model is set apart under `retrieval`; offline that is `ollama:embeddinggemma-2:740m`, and a new one builds the index again. The reranker is set under `retrieval_rerank`; offline that is `none` or `local:<Hugging Face id>`.

A model the project has not measured needs measuring: `make pipeline` builds the reports with it, and `make eval` scores it against the same limits. The offline models were last run end to end in E12 and E13.

## Web app

A React app (`web/`, Vite + TypeScript) on a FastAPI backend (`src/esg/api/`), built in Phase 7. The backend only wraps functions the pipeline and the query graph already have, so a number shown in the app is the one in the database.

A report library on the left sets what Ask and Compare work on: each processed report is a card with a checkbox, and a card opens the report. Below it, a link leads to the Reports page for the reports still to add.

- **Ask (the start page):** a conversation with the reports in scope.
  - Example questions are worded for the companies in scope.
  - Each answer lists its sources as cards: the report, the page and what it says. A card opens the page with the cell or passage framed. Values the app converted, ranked or added sit under "How it was calculated".
  - Each answer says whether every number was found in its sources, naming any that was not, and an answer about a metric links to it on the Compare chart.
  - With one report in scope, a panel shows the report, its key figures, the standards it names and the yearly values of the metric asked about last.
- **A report:** tabs beside a conversation with that report.
  - **Overview:** its period, E/S/G coverage, four KPIs of the year with the change, four highlights from its summary, the standards it names and its targets in one line ("6 targets · 3 achieved · 2 new").
  - **Topics, KPIs, Entities and Targets** each have a tab; entities can be filtered.
- **Compare:** a KPI of the companies in scope on one chart, by year.
  - **One line per company:** each year comes from the company's newest report in scope that gives it, since later reports often restate earlier years (in the corpus, 33 of 225 company-years). A restated value is marked ↺, and its tooltip says what the older report gave.
  - **Two views:** the values on a log scale, or each company's change since the first year they all report.
  - **Metrics list:** each metric says in how many of the reports it has a value.

  Selecting a point or a value opens its cell on the page.
- **Reports:** the catalogue by company. Each report is ready, being built, waiting in line or still to add.
  - **Add and Add all:** "Add" puts one report in line, "Add all" a company's reports. Each shows its time and cost, measured on the reports already built (`esg.estimates`, `GET /api/estimates`), so the estimate follows every build. On the 28 built reports this is about 3–7 seconds and $0.002–0.006 a page on your OpenRouter key; with fewer than five built, the app's own figures stand in.
  - **Building:** a report not on this computer yet is first downloaded from its company's site, registered and checked. Reports are built one at a time, and a report waiting in line can be cancelled.
  - **First run:** with no report ready, the app opens here. Without `OPENROUTER_API_KEY` in `.env`, adding is off and the page says why.
- **Add a report:** upload a PDF.
  - The app first checks whether the report is already in the library (same file, or the same text on its first pages).
  - It suggests the company, year, period and title from the cover; the user confirms them. The year is the latest one the cover names whose period ended before the report came out, so a title year that is the publication year ("2026 Environmental Report") or a goal year is not taken.
  - A scanned PDF without a text layer is stopped with that reason, rather than built into an empty report.
  - The pipeline's own stages then build it in the background, in the same line as reports added from the catalogue, and the screen follows each stage. It takes about 3–8 seconds a page.
  - A company outside the catalogue is added too. Uploaded reports and companies are kept under `data/uploads/`, apart from the curated catalogue.
- **Mark an answer:** under each answer, "Right" or "Wrong", with a note.
  - **What is kept:** the mark, the question as asked and as understood, the answer, its sources, the reports in scope and the conversation, in `data/app/feedback.sqlite` on this computer.
  - **Turning marks into questions:** `uv run python -m esg.qa.feedback` lists the answers marked wrong as candidate questions. A jury checks a question on its report before an evaluation set takes it.
- **Evaluation:** what a jury of three model families (GPT, Gemini, Claude) said about the system's answers in the evaluation runs.
  - **Answers:** 199 answers of 11 runs (E19: questions on NVIDIA's FY2025 report and across the five companies' latest reports, 37 different questions, by the retrieval chain and the query graph, with Qwen and GPT; the app's own setup got 37 of 37 fully supported), each with its question, its set's reference answer and the answer. Each juror splits the answer into claims and says, with its reason, whether the report text the answer was given supports each; a verdict holds when two of the three agree. Filters show the answers not fully supported or those the jurors split on, and a run's row shows its answers only.
  - **Summary bullets:** 257 bullets of 7 summary runs on the pilot report (E11, E31), each with each juror's verdict and the problem it saw.
  - **Where it comes from:** `eval/judged/`, exported from the MLflow store with `make judged`, so a fresh clone shows it too. The runs used the prompts of their day; the app answers with later versions.
  - **Asked in the app:** a third tab lists the answers of this app someone put to the jury with "Ask the jury", newest first, each with its reports, its verdict and each juror's claims. They come from the answers kept for the jury (`data/app/jury.sqlite`, 30 days; `esg.qa.jury.asked`).
- **Ask the jury:** under each answer, three models of other families (GPT, Gemini, Claude; `qa_jury` in `configs/models.yaml`) check whether the answer holds.
  - **How:** each juror splits the answer into claims and says, with its reason, whether the passages and facts the answer was given support each claim, and whether the answer addresses the question. A verdict holds when two of the three agree, as in E19.
  - **Cost:** measured at $0.031 for an answer over one report and $0.038 for one across two, in 3–5 seconds, on your OpenRouter key.
  - **What is kept:** the server keeps each answer with that text for 30 days and a verdict of all three jurors for good (`data/app/jury.sqlite`), so asking about the same answer again costs nothing.
- **Remove a report:** from its page, asked once more first.
  - An upload goes as a whole: its PDF, its catalogue row, everything built from it, and a company it brought that has no other upload.
  - A report of the curated catalogue loses only what was built for it (its KPIs, entities, summary and search index). It stays in the catalogue, with its PDF, and can be processed again: the catalogue is kept by hand and versioned, and some PDFs were fetched by hand.

```bash
make app           # the built app served by the backend, one port: http://localhost:8000
make api           # or, to work on the app: backend on http://localhost:8000 (endpoints at /api/docs)
npm ci --prefix web  # once
make web           # app on http://localhost:5173
make check-web     # lint, types, tests and build, as in CI
```

### In Docker

One image holds the app: the FastAPI backend serves the built React app and keeps the pipeline's code, so a report uploaded in the container is built there too. Data, model downloads and secrets stay outside the image. Development stays native, because Docker on macOS cannot use the Apple GPU; the image takes CPU-only PyTorch.

```bash
make docker-build  # Docker must be running
make docker-run    # app on http://localhost:8000, with ./data mounted, .env passed and models cached in a volume
```

`compose.yaml` runs the app and the MLflow UI side by side, both from that image, so MLflow is the version `uv.lock` pins:

```bash
docker compose up --build  # app on http://localhost:8000, MLflow on http://localhost:5001
```

- **MLflow:** it reads the project's `mlflow.db`. The project folder is mounted at its own path, because the store records each run's artifacts by their absolute path.
- **Tracing:** with `ESG_TRACING=1` in `.env` or the shell, the app traces every question to the MLflow service (`MLFLOW_TRACKING_URI=http://mlflow:5000`). MLflow accepts the app's requests because the service names its host (`--allowed-hosts`); by default it allows only localhost.

CI builds the image on every push and checks that the app and the pipeline's stages import in it.

## KPI extraction

Each report table goes through three steps:

1. **The LLM names the metrics.** It is told which row reports which metric, reading group rows the way a person does ("Market-based" under "Scope 2 emissions" is Scope 2, market-based). It never writes a number.
2. **Code reads the values.** Every number, year and unit comes from the cell, and units are converted through the table in [`configs/kpi_schema.yaml`](../configs/kpi_schema.yaml). Units are read by rules, not by a list of each company's spellings: case, spacing, plurals, "CO2-e" and scale words ("millions of tonnes") do not matter, while case is kept where it changes a unit ("Mt" megatonnes, "MT" metric tons). A table the parser broke is rebuilt from the PDF's own words. A footnote mark set small after its number ("3.31¹") stays apart from it, and a table that starts a new section under its own year header reads that section by it. Where a table cannot be read safely, such as column groups that repeat each year, no value is given rather than a wrong one.
3. **Code checks the values.** Totals must add up, shares must stay within 0–100 %, and large jumps from one year to the next are flagged. A flagged value is kept and shown with its warning. One kind of value is left out: a share read with no unit and outside 0–100 is an amount from a neighbouring row, not a share.

The method was chosen by experiment. Each candidate was scored against hand-checked gold values: two development sets (NVIDIA FY2025, Alphabet's GHG table) and a held-out test set (Amazon's carbon footprint table), measured once after the method was frozen:

| Method | F1, development (157 values) | F1, held-out test (64 values) | Wrong values on test |
| --- | --- | --- | --- |
| Rules (row labels matched to the schema) | 0.63 | 0.67 | 0 |
| LLM writes the values | 0.79 | 0.31 | 9 |
| **LLM names the metric, code reads the value** | **1.00** | **0.84** | **0** |

The method was chosen with Qwen3 30B-A3B. The model was then compared the same way, with the method fixed. The candidates were scored on the development sets, and the chosen one was measured once on the test set:

| Model (local, through Ollama) | F1, development | LLM time, development | F1, held-out test |
| --- | --- | --- | --- |
| **Qwen3.8 27B** (dense, August 2026) | **1.00** | 299 s | **0.89** |
| Qwen3 30B-A3B (mixture of experts, about 3B parameters active) | 1.00 | 90 s | 0.84 |
| Qwen3.6 35B-A3B (mixture of experts) | 0.91 | 99 s | – |
| Qwen3 4B Instruct | 0.65 | 92 s | – |

Qwen3.8 27B keeps the development score, and on the test table it no longer takes Amazon's total footprint for Scope 1 + 2. It is about three times slower, which suits a pipeline that runs offline. Its remaining test errors are 7 intensity values whose unit phrasing is not in the schema. The smaller and mixture-of-experts candidates skip whole tables, such as NVIDIA's energy, waste and water tables. The gold sets, the metric and every experiment are described in [`docs/evaluation.md`](evaluation.md).

The KPIs are seven core metrics: Scope 1, Scope 2 (market-based) and Scope 3 emissions, energy consumption, the renewable electricity share, the recordable injury rate and women in the workforce. They are the ones most of the companies give year after year; water, waste and women on the board were read until 27.12.2026 and left out for that reason (E36), and a question about them is answered from the report's text. Two more rows are read as checks and never shown: location-based Scope 2, so that it cannot pass for the market-based value, and the Scope 1 + 2 total, which the two parts must add up to. An injury rate is put on one basis, cases per 200,000 hours, whether the report counts per 200,000 hours (OSHA, "TRIR") or per million; a rate that covers one country only ("(U.S.)") is marked. Scope 3 categories, intensities per revenue and data-centre metrics were dropped when the whole corpus showed how few of the five companies report them in tables.

### Which reports it reads

The KPI tables are read as English reports in US number format write them: a comma sets off thousands and a point starts the decimals ("12,952", "1,234.5"), years are headed "2025", "FY25" or "FY2025", and units are ones the schema knows. Other reports fail closed, with no value rather than a wrong one:

- A report whose tables write decimals with a comma ("1.234,5", "0,8", "45,2 %") gets no KPIs, and its page in the app says why. In such a report "12.952" means twelve thousand; read the US way it would be a thousand times too small.
- Numbers grouped by spaces ("82 779 476", "33 061") or apostrophes ("12'345") are not read as values.
- A year column such as "2023/24", a unit the schema does not know, charts and scanned pages (no OCR) give no value.

The number format matters only for the KPI tables: questions, entities and summaries read the report's text.

The app reads English reports. An upload whose first pages do not read as English (common English words make up 19–27 % of the words on the first pages of the 28 reports tested, and 0–3 % of German, French or Spanish text) gets a note before it is built, saying its answers, entities and KPIs may be missing or wrong.

### Reports it was not built on

The reading rules were made general by uploading reports the code had never seen. Each problem was fixed by a rule rather than a company-specific entry:

| Uploaded report | What went wrong | Rule added |
| --- | --- | --- |
| Nestlé 2023 (food) | "3.31¹" read as 3.311; the renewable share of all energy taken for renewable electricity; "Million tonnes" unknown; a "Total" row read from another column group | footnote marks by the size and height of their ink; a sharper metric definition; emissions in a mass unit are CO2e; column groups are not read |
| Alphabet FY2025 (environment only) | rows of a second section (water, a KPI then) read with another section's columns; "Metric \| tons" split over two cells | each section by its own year header; a split unit joined |
| Intel 2021 | "(billions of gallons)" read as gallons, a billion times too small | a unit never loses its scale word |

On Alphabet's GHG table, checked by hand earlier, the upload read 35 of 35 values right.

### Test sets a jury made

New test reports were added without anyone's reading of the pipeline: three model families (GPT, Gemini, Claude) each read an image of the page and listed its values, and a value is in the set when two of three agree (`python -m esg.eval.kpi_jury`). On AMD FY2025, Micron FY2025 and Equinix FY2023, with Amazon's table, the extractor first scored F1 0.918 with no wrong value, its result on tables it had never seen. The misses were two general errors, and three rules fixed them: a year column with a note ("2019 (Baseline)"), a renewable share that is of electricity or of all energy depending on what the table consumes, and a Scope 1 + 2 total whose label does not say so but whose values are the sum. After them: F1 0.981, every gold value found, no wrong value; the sets that showed the errors are no longer held out, so this figure says the rules work, not how a new report would score. On the seven KPIs of today alone, the blind score is F1 0.946 (61 of 68 values, none wrong), and every gold value is read right now. Details in [`docs/evaluation.md`](evaluation.md) (E24).

```bash
make eval-kpi                                                  # score the chosen method on the development sets, logged to MLflow
uv run python -m esg.eval.kpi --method llm_mapper --split test  # the held-out test set
uv run python -m esg.eval.kpi --method llm_mapper --split all --set social  # the social KPIs
uv run python -m esg.eval.kpi --method llm_mapper --model qwen3:4b-instruct  # another Ollama model
```

## Retrieval

Questions are answered from passages of the report, found by a hybrid search led by meaning:

1. **Chunks.** The report is split by section (up to about 380 words), and every table row becomes a chunk of its own, written as a sentence with its group and years: "GHG Emissions (MT CO2e) › Scope 1: FY25 12,952; FY24 11,896; FY23 9,672". A table the parser broke is rebuilt from the PDF's words first.
2. **Search.** An embedding model (Voyage 4 large, through OpenRouter, vectors stored in ChromaDB) ranks the chunks by meaning and BM25 by the question's words. Reciprocal rank fusion merges the two, with BM25 at a tenth of the embeddings' weight (E13b): at equal weight, word matches pulled the wrong chunks up for questions asked in a user's own words.
3. **Reranking.** A cross-encoder (Voyage's rerank-3, through OpenRouter) reads the question with each of the first 30 candidates and puts the passages that answer it first (E28). If the call fails, the search keeps the first stage's order.

The setup was chosen by experiment, scored against 20 hand-checked questions about the pilot report. Each question was asked as written and again in a user's own words. Word matching collapses on the paraphrased questions. A small local embedding model needed BM25 beside it (E6), but a strong one does better alone (E13):

| Retriever (section chunks, table rows) | Recall@5, as written | Recall@5, paraphrased | Evidence within the answer's 1,500 words, paraphrased |
| --- | --- | --- | --- |
| BM25 | 0.91 | 0.53 | — |
| Hybrid, EmbeddingGemma 2 (E6) | 1.00 | 0.62 | 0.79 |
| Hybrid, Voyage 4 large, BM25 at equal weight (E13) | 1.00 | 0.66 | 0.79 |
| **Hybrid, Voyage 4 large, BM25 at weight 0.1 (E13b)** | 0.94 | **0.86** | **1.00** |

The reranker was chosen on a larger set: 68 questions over all 25 reports, drafted by a model from the indexed chunks and kept only where a jury of three model families found the facts on the evidence (`eval/retrieval/reports25.yaml`). Every candidate reranked the same first-stage results:

| Reranker | MRR@10, as written | MRR@10, paraphrased | Evidence within the 1,500 words, paraphrased | Questions gained / lost | Added per question |
| --- | --- | --- | --- | --- | --- |
| None (hybrid search alone) | 0.805 | 0.648 | 0.956 | | |
| **Voyage rerank-3** | 0.931 | **0.846** | **0.985** | **+2 / −0** | 0.5 s, $0.0003 |
| Voyage rerank-3-lite | **0.933** | 0.820 | 0.971 | +1 / −0 | 0.4 s, $0.0001 |
| Cohere rerank-5-fast | 0.863 | 0.756 | 0.926 | +0 / −2 | 0.4 s, $0.0001 |
| bge-reranker-v2-m3, local | 0.804 | 0.540 | 0.779 | +0 / −12 | 1.4 s, free |

"Questions gained / lost" counts, for the paraphrased questions, those whose evidence entered or left the answer's 1,500 words against the search alone.

With the reranker in place, the chunk size no longer matters on this set: sections of 200, 380 and 600 words, and searching paragraphs but reading their sections, stay within one of the 68 questions of each other (E29), so the 380-word sections stay.

The vector store was compared too (E30): on the app's 11,434 vectors, ChromaDB, LanceDB and Qdrant give the same search results as an exact search, in about 15–20 ms, while embedding the question and reranking take most of a search's second. A compressed index (LanceDB IVF-PQ) loses evidence unless its candidates are ranked again by the full vectors. ChromaDB stays.

Chunking, retrievers, table forms, embedding models and the metrics (recall@k, MRR, context precision and recall) are described in [`docs/evaluation.md`](evaluation.md).

```bash
make eval-retrieval  # score every chunking and retriever on the QA gold set, logged to MLflow
uv run python -m esg.eval.search --rerank none openrouter:mongodb/rerank-3  # the app's search, with and without a reranker (E28)
```

## Question answering

A question is answered by a query graph (LangGraph, `esg.qa.graph`) from two lookups that run at the same time: the values and targets of the database it needs, and the passages the retriever finds. The model (Qwen3.8 27B, through OpenRouter) reads both labelled with their pages and returns the answer, the facts and passages it used, and whether the reports cover the question at all. Every answer therefore cites pages and table cells, and when the passages do not hold the answer it says the report does not say, rather than guess.

Code then checks every number of the answer (`esg.qa.verify`) against what the model read: the facts and passages, the reports' titles and periods, and the question. The page numbers of the passages and the days of a period are no source for a value: an invented "81 %" does not pass because its passage stands on page 81. A fiscal-year label counts as its year ("FY25" is 2025, as in the summaries' check), and the digits of a name ("CO2e", "PM2.5") are not numbers. A number not found is named under the answer instead of the ✓.

Measured on 244 real answers (T184: the pilot's gold questions as written and paraphrased, the 68 questions over all 25 reports, both ways, and the 17 questions across the five companies): no answer was flagged for a number its sources write. 15 of the 85 answers the pilot found were flagged, each for a number the model calculated itself, such as a change in percent ("a reduction of about 81.6%" from 70,343 to 12,952); all fifteen calculations were right, but none of those numbers is in the report. The query graph computes such changes by code, so its answers were not flagged. Since E35 it answers questions over one report too: on the pilot's 50 questions, 2 % of the answers are flagged instead of 18 %, as many are right, and an answer takes about 1.5 s longer.

**One report.** When the database holds nothing for a question, or its values do not answer it, the answer comes from the passages alone, with a prompt that lets the model work out a change the question asks for (`esg.qa.answer`). Such a number is the model's own and stays marked.

**Sources of a computed number.** A change, ranking or sum brings the values it was computed from as sources, so each can be opened on its page.

Measured on the 20 gold questions with passages alone, against reading the whole report in one prompt:

| Context given to the model | Correct, as written | Correct, paraphrased | Seconds per question |
| --- | --- | --- | --- |
| **Retrieved passages, hybrid Voyage 4 large + BM25 ×0.1 (E13b), model through the API** | **1.00** | **1.00** | **1.5–3** |
| Retrieved passages, hybrid EmbeddingGemma 2 (Phase 4), local model | 1.00 | 0.78 | 21 |
| The whole report (about 23,000 tokens), local model | 1.00 | 1.00 | 286–356 |

In Phase 4 every miss on the paraphrased questions was a passage the retriever did not find, answered with "the report does not say"; with Voyage embeddings and a light BM25 (E13b) none is missed. No answer gave a number that was not in its passages. Correctness, false abstention, citation precision and recall and numeric faithfulness are described in [`docs/evaluation.md`](evaluation.md).

Over several reports the graph makes sure every company's value is there, because one search does not always bring the right table row of every report.
- **Facts from the database:** the graph reads the values from the database, with page and table cell. Code puts them in one unit and computes changes, rankings and sums; the model only phrases them.
- **Targets from the database:** a question about targets ("which climate targets have they missed?") gets the targets the summary of each company's newest report lists on the topic, with level, deadline, status and pages, alone or beside KPI values. On 13 such questions the share of right facts rose from 0.83 to 0.94 (E34).
- **Cautions:** a value a check flagged, such as a Scope 2 whose table names no method, keeps its caution in the facts and under the answer.
- **Number check:** code checks every number of the answer against its sources. On a miss the model answers once more, and a miss that stays is marked.
- **Unit check:** for a value that is no KPI, such as water, companies' values come from the text in the units they wrote ("62,033 thousand m³", "409,814 m³"). When an answer compares such values, code puts them in one unit and the model answers again (E36).

On 17 questions across the five companies' latest reports (compare, trend, total and a future year no report holds), whose values come from the KPI store and were each confirmed on their table by a jury of three model families (mean of three runs, 27.12.2026, E36):

| | Correct | Evidence cited | Numbers found in the sources | Seconds per question |
| --- | --- | --- | --- | --- |
| Retrieval chain over the five reports, today's search | 0.95 | 0.82 | 0.89 | 2.3 |
| **Query graph** | **1.00** | **1.00** | **0.99** | **3.2** |

When the graph was chosen, the chain scored 0.57: a search per company (E25) and the reranker (E28) came later and closed most of the gap. What the graph still adds is the last question in 17, the source of every value, and changes and sums computed by code instead of the model. The questions were drafted from the store the graph reads, so they favour it: they ask only for values the pipeline had already read. Earlier, on 16 questions across NVIDIA's, Alphabet's and Amazon's reports with answers from hand-checked KPI tables (E17b, three runs), the graph answered 0.99 as written and 1.00 paraphrased, the chain 0.61 and 0.36.

The whole way is one LangGraph graph (`esg.qa.flow`, [diagram](langgraph_query_flow.png)): the question is understood first (a follow-up written out in full, an off-topic question answered without looking anything up), then answered by the query graph, which runs inside it as a subgraph. The app streams each step as it ends (`POST /api/ask/stream`, server-sent events), so while a question is answered the page says what is being done: understanding the question, looking up values and passages, writing the answer, checking every number.

**Answers asked again come from a cache** (`esg.qa.cache`, `data/app/answers.sqlite`). The key is the question as the question step wrote it, so a follow-up keys as the question it stands for, plus the reports in scope and a fingerprint of everything else an answer depends on:
- the models and the search settings (`configs/models.yaml`);
- the answering prompts and code;
- each report's index;
- the database.

A report built again, a changed setting, prompt or code makes a new key, so no answer from before a change is served. A question over two reports took 10.3 s the first time and 0.9 s the second time, most of it the question step; the answer was the same. `answer_cache.use: false` in `configs/models.yaml` switches the cache off; deleting the file empties it.

A conversation is kept by the server: LangGraph's checkpointer stores the graph's state under the conversation's id (SQLite, `data/app/conversations.sqlite`), and the last step adds the turn to it, so a follow-up such as "and its target for that share?" is understood from the turns the server holds (`GET /api/conversations/{id}` lists them). The browser still sends its own turns with each question; they stand in when the server holds none, after a restart or on another instance of the app.

```bash
make eval-qa  # answer the gold questions and score the answers, logged to MLflow
uv run python -m esg.eval.corpus --runs 3            # chain and graph on questions across reports
uv run python -m esg.eval.corpus_draft --verify      # redraft that set from the KPI store, jury-checked
uv run python -m esg.qa.graph "Which of NVIDIA, AMD and Amazon emitted the most Scope 1?"
make eval     # quality gate: KPIs, search, answers, graph, a summary, entities, questions and prompt injection (~10 min, ~$0.2)
make eval-full  # the gate, then the questions a jury judges (~$0.15 more)
make experiments  # docs/experiments.md: every experiment with its decisions and MLflow runs
make judged  # eval/judged/: the answers and summary bullets the jury judged, for the Evaluation page
```

## Named entities

The `entities` stage lists what a report names, in eight labels: organization (companies, NGOs, public bodies, and the alliances and initiatives companies join), standard (frameworks, regulations and certifications), person, role, location, product, material and technology. The LLM (Qwen3.8 27B) reads the report a page at a time with the annotation rules in its prompt (`prompts/ner_llm_v3.md`). A name is kept only where it occurs in the text as written. Code then cuts each name to its shortest complete form: "Responsible Business Alliance (RBA)" gives the name and its abbreviation, folded into one entity. Names in legal boilerplate, events and the company's own units are left out. A second call per page describes each entity found in a few words: "wafer foundry partner", "assures the FY25 GHG data" (E15). A report the size of the pilot takes a few minutes through the API (about 8 on the local model).

Measured on 269 hand-annotated mentions on 12 pages of the five FY2025 reports of the corpus at the time ([`docs/evaluation.md`](evaluation.md)). Two of those reports have since left it: on the 235 mentions of the three that remain, today's extractor scores F1 0.87 (three runs, 0.853–0.880) and the dictionary 0.50.

| Extractor | Precision | Recall | F1 |
| --- | --- | --- | --- |
| Dictionary and patterns (baseline) | 0.80 | 0.36 | 0.50 |
| GLiNER 2.5 · GLiNER-Relex · NuExtract3 (E7, ten labels) | 0.18–0.24 | 0.45–0.52 | 0.25–0.32 |
| Qwen3.8 27B, one paragraph at a time (E7, ten labels) | 0.64 | 0.66 | 0.65 |
| Qwen3.8 27B, a page at a time, names cleaned (E8, ten labels) | 0.79 | 0.77 | 0.78 |
| **The same with eight labels (E10)** | **0.86** | **0.86** | **0.86** |

- **The zero-shot NER models find names but cannot tell the ones the report says something about from the rest;** the LLM can.
- **Asking fixed questions (E9) was tried and dropped.** The report is asked 13 questions and the LLM reads only the passages retrieved for each, such as "Which standards does the report follow?". It missed a third of the key entities, because each question keeps only its own answers. On the pilot it was no faster.
- **Merging two pairs of labels (E10) removed the main disagreement.** Initiative went into organization and certification into standard: is the Responsible Business Alliance an organization or an initiative?

```bash
uv run python -m esg.eval.ner      # score the extractors on the gold set, logged to MLflow
```

## Summaries

The `summarize` stage writes every report on one template (`configs/summary.yaml`), so reports can be read side by side. The model reads the report in batches of pages and notes the current state and the targets, with their pages. One call per topic then writes the bullets from those notes. The topics are climate, energy, water, circularity, nature, supply chain, people and governance. The targets go into a table: goal, level, base year, deadline, status, progress and pages. Code drops a bullet that cites no page the model read, and checks every number against the pages cited. The KPIs at the top of a summary come from the database, never from the model.

Scored on the pilot report, three runs (E11, [`docs/evaluation.md`](evaluation.md)):

| Method | Runs with a summary | Bullets the cited pages support | Numbers found on the cited pages | Targets F1 | Cost per report |
| --- | --- | --- | --- | --- | --- |
| **Page batches, then one call per topic** | **3 of 3** | **0.92** | **0.99** | **0.85** | $0.05 |
| The whole report in one call | 2 of 3 (0 of 2 on a 117-page report) | 0.91 | 1.00 | 0.86 | $0.02 |

- **Support** is judged by three models from other families (GPT, Gemini, Claude); a bullet counts when two of the three say its pages support it.
- **Targets** are scored against the targets two of the three models list when each reads the whole report.
- **Calls:** one provider with thinking off, four calls at once (E31). This keeps the scores and summarizes a 122-page report 2.2× faster than any provider at effort low, one call at a time.
- **The jury catches what the number check cannot.** One bullet gave FY24's water consumption as its withdrawal: both numbers were on the page, so only the jury caught it.

```bash
uv run python -m esg.eval.summary silver  # the jury lists the targets: eval/summary/<doc_id>.yaml
uv run python -m esg.eval.summary score --runs 3  # summarize, judge and score, logged to MLflow
```

## Data

The corpus is defined in [`data/manifest.csv`](../data/manifest.csv): one row per report, with the source URL on the company's official website.

The app's library is 15 reports of three chip companies, each with one yearly report covering environment, social and governance and holding its own data tables:

| Company | Role | Report series | Fiscal years |
| --- | --- | --- | --- |
| NVIDIA | compute chips | Sustainability / Corporate Responsibility Report | FY2021–FY2025 (ends late January) |
| AMD | compute chips | Corporate Responsibility Report ("2024-25" covers 2024) | 2021–2024 calendar years, FY2025 (ends late December) |
| Micron | memory | Sustainability Report (the "2026" report covers FY2025) | 2021–2023 calendar years, FY2024–FY2025 (ends late August) |

NVIDIA and AMD design chips and have them made; Micron runs its own factories, so its emissions and energy use are far higher. A comparison shows this difference in business as much as anyone's progress.

**Reports kept for the tests.** The manifest's `use` column marks ten more reports, Amazon's and Equinix's of 2021–2025, as `test`: the pipeline builds them and the evaluation sets read them, but the app does not list them. About half of the questions in those sets are about them, so they show that the system also works on companies outside its library. Alphabet's FY2025, Intel's 2021 and Nestlé's 2023 reports, uploaded to try reports the code had never seen, serve the same purpose. Uploading a report kept for the tests adds it to the library like any other.

Each company's 2020 report is kept out of the catalogue to try the upload.

Each report records the fiscal year it covers and the year it was published as separate fields, since a report's title year often differs from both. The reports remain the property of their publishers; the pipeline downloads them from the official URLs and the repository does not redistribute them.

## Project structure

```text
├── web/              React web app (Vite + TypeScript)
├── configs/          company metadata and the list of pipeline stages
├── data/manifest.csv report catalogue (other data is produced by the pipeline)
├── docs/             how it works, evaluation, experiments, diagrams (make diagrams)
├── eval/             hand-checked gold sets (KPIs, questions, entities)
├── src/esg/          Python package, one subpackage per pipeline stage
│   ├── ingestion/    manifest schema, download, register and validate stages
│   ├── parsing/      parse (Docling) and clean stages
│   ├── extraction/   KPI schema, rules, LLM mapper, checks and the kpi stage
│   ├── indexing/     chunking, retrievers and the index stage
│   ├── ner/          entity extraction, name cleaning and the entities stage
│   ├── summarization/ the summarize stage (topics, targets, number check)
│   ├── storage/      build_db stage (SQLite)
│   ├── qa/           query graph (LangGraph), answers from passages and the entry point
│   ├── api/          FastAPI backend for the web app
│   ├── eval/         scoring against the gold sets
│   ├── stages.py     each report on its own, one run of a stage at a time
│   └── viewer.py     page rendering with highlight boxes
├── tests/            unit tests
├── prompts/          versioned LLM prompts
├── params.yaml       pipeline parameters
├── Dockerfile        the app in one image (API + built web app + pipeline code)
└── Makefile          entry point for every command
```

## Development

```bash
make check          # lint (ruff) and unit tests (pytest), the same checks CI runs
make validate-data  # cross-check catalogue, downloaded PDFs and registry
make eval-kpi       # score KPI extraction on the development gold sets
make mlflow         # browse experiment runs on http://localhost:5001
make diagrams       # render the diagrams in docs/ from their .mmd files
```

Commits follow [Conventional Commits](https://www.conventionalcommits.org/). CI runs `make check` on every push and pull request.

### Traces

Set `ESG_TRACING=1` to trace every question in MLflow (experiment `qa_traces`, tab Traces of `make mlflow`): the question as a whole, the step that understands it, the search with the passages it found, the reranker with its scores, every model call with its tokens, and in the query graph each node. Tracing is off by default, so tests and ordinary runs leave no traces.

```bash
ESG_TRACING=1 make app   # every question the app answers leaves a trace
```

```
ask                      4.3 s   one question over AMD's 2024 report
  understand             1.1 s   model call: the question in the report's terms
  retrieve               0.8 s   BM25 + Voyage: the passages within 1,500 words
    rerank               0.5 s   Voyage rerank-3 over the first 30 candidates
  answer                 0.7 s   model call: the answer and its citations
```
