# ESG Intelligence Assistant

Source-grounded analysis of corporate sustainability reports. Extract ESG metrics, compare companies across years and ask questions in plain language, with every number traced back to the page it came from.

[![CI](https://github.com/bunyamin-polat/esg-intelligence-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/bunyamin-polat/esg-intelligence-assistant/actions/workflows/ci.yml)

> **Status:** the 25 reports of the corpus are built end to end (KPIs, entities, summaries, search index), the web app asks, compares and shows them, and reports from other companies can be uploaded. Next: deployment on Google Cloud Run; see the [roadmap](#roadmap).

## Why

Sustainability reports run to a hundred pages or more, mix narrative with tables and charts, follow different fiscal calendars and name the same metric in different ways. Answering "how did Scope 1 emissions change over five years?" across several companies means hours of reading. ESG Intelligence Assistant turns these reports into a structured, verifiable knowledge base.

## Features

| | Feature | Status |
| --- | --- | --- |
| 📄 | **Single-report mode**: upload a PDF and get a summary, the ESG entities it mentions, its extracted KPIs and a chat scoped to that report | Available (web app; about 3–8 s a page to build) |
| 📊 | **Multi-report mode**: a curated corpus of 25 reports from NVIDIA, AMD, Micron, Equinix and Amazon (FY2021–2025), each covering environment, social and governance in one report, with side-by-side KPI charts (one line per company, restated values marked), summaries and corpus-wide Q&A | Available (25 reports) |
| 🔎 | **Source-grounded answers**: every value and answer cites its report and page; across reports, numbers come from the structured store and are computed by code, never by the LLM | Available (all reports; the query graph is evaluated across the five companies, and a bounded agent was measured against it and left out, E26) |
| 🧾 | **Document parsing**: each report becomes headings, paragraphs, tables (cell by cell), chart text and text set on photos (KPI callouts, certificates), every element tied to its original page and position; navigation menus, page headers and footers and decorative images are dropped | Available (25 reports and uploads) |
| 🧮 | **KPI extraction**: ten core environmental metrics (Scope 1, Scope 2 market- and location-based, Scope 3, energy use, renewable electricity share, water withdrawal and consumption, waste generated and its diversion rate) read from report tables. An LLM names the metric each table row reports; code reads every number, year and unit from the cell, and plausibility checks flag doubtful values | Available (25 reports; tested on three reports from outside the corpus; English reports in US number format, see [which reports it reads](#which-reports-it-reads)) |
| 🔍 | **Retrieval**: each report is split into section chunks, with every table row written as a sentence ("Scope 1: FY25 12,952; FY24 11,896"); single-report hybrid search (BM25 + Voyage embeddings) and company/year-stratified hybrid search across multiple reports, chosen by experiment | Available (all reports; evaluated on pilot and 25-report corpus) |
| 🏷️ | **Named entities**: the organizations and initiatives, standards and certifications, people and roles, places, products, materials and technologies a report names, each with the pages it appears on. An LLM reads every page, chosen by experiment over GLiNER, NuExtract and asking fixed questions | Available (all reports; evaluated on five reports) |
| 📝 | **Report summaries**: every report on the same template: the KPIs of its year, then per topic (climate, energy, water, circularity, nature, supply chain, people, governance) the current state and the targets in bullets with their pages, a targets table and the standards it names. Every number is checked against the cited pages | Available (all reports; evaluated on the pilot) |
| ⚙️ | **Reproducible data pipeline**: one command rebuilds the corpus from the report catalogue, with data validation | Available |

## How it works

Two layers: an offline **build** pipeline turns reports into rebuildable artifacts, and the **serve** layer answers questions from those artifacts at request time. Uploaded reports go through the same pipeline functions, one document at a time.

```mermaid
flowchart LR
    subgraph build["Build · offline · make pipeline"]
        M["Report catalogue"] --> D["Download"] --> R["Register + validate"] --> P["Parse · Docling"] --> C["Clean"]
        C --> N["Entities · LLM"]
        C --> K["KPIs · LLM"]
        C --> S["Summaries · LLM"]
        C --> I["Index · embeddings + BM25"]
        N --> DB[("SQLite")]
        K --> DB
        S --> DB
        I --> V[("Vector index")]
    end
    subgraph serve["Serve · runtime · FastAPI + React + LangGraph"]
        Q["Question"] --> G["Query graph"] --> A["Answer + citations"]
        U["Uploaded PDF"] --> F["Same pipeline functions, one document"]
    end
    DB --> G
    V --> G
```

## Quickstart

Requirements: macOS or Linux, [uv](https://docs.astral.sh/uv/), `make`, `git` and [Node.js](https://nodejs.org) 22 for the web app. Plan on 16 GB of memory: reading a long report's layout and tables (Docling) peaks at 9–13 GB, set by its heaviest pages, not its length; Docling's queue settings and reading page ranges did not lower it (T174). The app builds one report at a time.

The LLM stages (KPIs, entities, summaries, answers) and the embeddings run through [OpenRouter](https://openrouter.ai). Use a key with a credit limit. A report takes about 3–8 seconds and $0.002–0.006 a page to build, about 5 minutes and $0.30 for a typical 84-page report.

```bash
git clone https://github.com/bunyamin-polat/esg-intelligence-assistant.git
cd esg-intelligence-assistant

make setup               # the Python 3.12 environment (with Docling, ~1.5 GB)
cp .env.example .env     # then set OPENROUTER_API_KEY in .env
make app                 # the app on http://localhost:8000
```

The app opens on the Reports page. Pick the companies or the single reports to build:
- Each report is downloaded from its company's site, then built on your computer, one at a time.
- The page shows each report's estimate and follows its build.
- A report is ready to ask, compare and read once it is built.
- You can also upload a report of another company.

To build the whole catalogue at once instead, run `make pipeline` (all 25 reports, about 2.5 hours and $7; see below). `make help` lists every command.

**Other models.** Every LLM role uses one model, the `llm` line of [`configs/models.yaml`](configs/models.yaml), by default `openrouter:qwen/qwen3.8-27b`. That line can name:
- **another OpenRouter model**, such as `openrouter:<id>`;
- **a model [Ollama](https://ollama.com) serves on your computer**, offline, such as `ollama:qwen3.8:27b` (about 18 GB);
- **a model on an OpenAI-compatible server of your own** (vLLM, LM Studio, llama.cpp, OpenAI), named `<server>:<model id>`. Add the server under `servers`: its address, and the variable in `.env` that holds its key.

The embedding model is set apart under `retrieval`; offline that is `ollama:embeddinggemma-2:740m`, and a new one builds the index again. The reranker is set under `retrieval_rerank`; offline that is `none` or `local:<Hugging Face id>`.

A model the project has not measured needs measuring: `make pipeline` builds the reports with it, and `make eval` scores it against the same limits. The offline models were last run end to end in E12 and E13.

`make pipeline` runs the stages listed in [`configs/pipeline.yaml`](configs/pipeline.yaml), each in its own process. A stage starts once the stages it needs are done, so KPI, index, entities and the summary, which all read only the clean report, run at the same time, and the database waits for all four; an upload runs its report the same way. A report that fails at a stage (a broken or scanned PDF, an answer the model never gives) is reported and skipped; the others go on, the database is built from those that succeeded, and the run ends with an error naming the stages that failed. Two runs of the same stage cannot write its files at once. Finished work is skipped: reports already on disk are not downloaded again, and a report is parsed again only when its PDF, the Docling version or the parse options change. The first run downloads Docling's models once; parsing the 40-page pilot report takes under a minute on an Apple M1 Max.

Parsed reports land in `data/processed/`: `docling/` holds Docling's lossless output, `clean/` the kept elements as JSONL (one element per line with its page, bounding box and section), the data figures, and a Markdown view with page markers for reading.

KPIs land in `data/processed/kpi/` (one observation per line, with its source page, table cell and flags) and in the SQLite database `data/db/esg.db`, which the app reads.

For question answering, the `index` stage writes each report's chunks to `data/processed/chunks/` (one chunk per line, with its pages, elements and boxes) and their embeddings to a ChromaDB store in `data/index/`. The embedding model is named in [`configs/models.yaml`](configs/models.yaml). A report is indexed again only when its clean output, the retrieval settings or the chunking code change.

The pipeline processes the reports listed under `active_docs` in [`params.yaml`](params.yaml). To parse other reports without changing that list, name them:

```bash
uv run python -m esg.parsing.parse --docs amd_fy2025_crr amazon_fy2025_sr
uv run python -m esg.parsing.clean --docs amd_fy2025_crr amazon_fy2025_sr
```

## Web app

A React app (`web/`, Vite + TypeScript) on a FastAPI backend (`src/esg/api/`), built in Phase 7. The backend only wraps functions the pipeline and the query graph already have, so a number shown in the app is the one in the database.

A report library on the left sets what Ask and Compare work on: each processed report is a card with a checkbox, and a card opens the report. Below it, a link leads to the Reports page for the reports still to add.

- **Ask (the start page):** a conversation with the reports in scope.
  - Example questions are worded for the companies in scope.
  - Each answer lists its sources as cards: the report, the page and what it says. A card opens the page with the cell or passage framed. Values the app converted, ranked or added sit under "How it was calculated".
  - The answer says whether every number was found in its sources, and an answer about a metric links to it on the Compare chart.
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
  - A company outside the five is added too. Uploaded reports and companies are kept under `data/uploads/`, apart from the curated catalogue.
- **Mark an answer:** under each answer, "Right" or "Wrong", with a note.
  - **What is kept:** the mark, the question as asked and as understood, the answer, its sources, the reports in scope and the conversation, in `data/app/feedback.sqlite` on this computer.
  - **Turning marks into questions:** `uv run python -m esg.qa.feedback` lists the answers marked wrong as candidate questions. A jury checks a question on its report before an evaluation set takes it.
- **Evaluation:** what a jury of three model families (GPT, Gemini, Claude) said about the system's answers in the evaluation runs.
  - **Answers:** 199 answers of 11 runs (E19: questions on NVIDIA's FY2025 report and across the five companies' latest reports, by the retrieval chain and the query graph, with Qwen and GPT), each with its question, its set's reference answer and the answer. Each juror splits the answer into claims and says, with its reason, whether the report text the answer was given supports each; a verdict holds when two of the three agree. Filters show the answers not fully supported or those the jurors split on, and a run's row shows its answers only.
  - **Summary bullets:** 257 bullets of 7 summary runs on the pilot report (E11, E31), each with each juror's verdict and the problem it saw.
  - **Where it comes from:** `eval/judged/`, exported from the MLflow store with `make judged`, so a fresh clone shows it too. The runs used the prompts of their day; the app answers with later versions.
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

CI builds the image on every push and checks that the app and the pipeline's stages import in it.

## KPI extraction

Each report table goes through three steps:

1. **The LLM names the metrics.** It is told which row reports which metric, reading group rows the way a person does ("Market-based" under "Scope 2 emissions" is Scope 2, market-based). It never writes a number.
2. **Code reads the values.** Every number, year and unit comes from the cell, and units are converted through the table in [`configs/kpi_schema.yaml`](configs/kpi_schema.yaml). Units are read by rules, not by a list of each company's spellings: case, spacing, plurals, "CO2-e" and scale words ("billions of gallons") do not matter, while case is kept where it changes a unit ("Mt" megatonnes, "MT" metric tons). A table the parser broke is rebuilt from the PDF's own words. A footnote mark set small after its number ("3.31¹") stays apart from it, and a table that starts a new section under its own year header reads that section by it. Where a table cannot be read safely, such as column groups that repeat each year, no value is given rather than a wrong one.
3. **Code checks the values.** Totals must add up, shares must stay within 0–100 %, and large jumps from one year to the next are flagged. A flagged value is kept and shown with its warning.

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

Qwen3.8 27B keeps the development score, and on the test table it no longer takes Amazon's total footprint for Scope 1 + 2. It is about three times slower, which suits a pipeline that runs offline. Its remaining test errors are 7 intensity values whose unit phrasing is not in the schema. The smaller and mixture-of-experts candidates skip whole tables, such as NVIDIA's energy, waste and water tables. The gold sets, the metric and every experiment are described in [`docs/evaluation.md`](docs/evaluation.md).

The KPIs are ten core metrics. Scope 3 categories, intensities per revenue and data-centre metrics were dropped when the whole corpus showed how few of the five companies report them in tables.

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
| Alphabet FY2025 (environment only) | water rows read with another section's columns; "Metric \| tons" split over two cells | each section by its own year header; a split unit joined |
| Intel 2021 | "(billions of gallons)" read as gallons, a billion times too small | a unit never loses its scale word |

On Alphabet's GHG table, checked by hand earlier, the upload read 35 of 35 values right.

### Test sets a jury made

New test reports were added without anyone's reading of the pipeline: three model families (GPT, Gemini, Claude) each read an image of the page and listed its values, and a value is in the set when two of three agree (`python -m esg.eval.kpi_jury`). On AMD FY2025, Micron FY2025 and Equinix FY2023, with Amazon's table, the extractor first scored F1 0.918 with no wrong value; the misses were two general errors, and three rules fixed them: a year column with a note ("2019 (Baseline)"), a renewable share that is of electricity or of all energy depending on what the table consumes, and a Scope 1 + 2 total whose label does not say so but whose values are the sum. After them: F1 0.981, every gold value found, no wrong value. Details in [`docs/evaluation.md`](docs/evaluation.md) (E24).

```bash
make eval-kpi                                                  # score the chosen method on the development sets, logged to MLflow
uv run python -m esg.eval.kpi --method llm_mapper --split test  # the held-out test set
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

Chunking, retrievers, table forms, embedding models and the metrics (recall@k, MRR, context precision and recall) are described in [`docs/evaluation.md`](docs/evaluation.md).

```bash
make eval-retrieval  # score every chunking and retriever on the QA gold set, logged to MLflow
uv run python -m esg.eval.search --rerank none openrouter:mongodb/rerank-3  # the app's search, with and without a reranker (E28)
```

## Question answering

A question is answered from the passages the retriever finds. The model (Qwen3.8 27B, through OpenRouter) reads them labelled with their pages and returns the answer, the passages it used, and whether the report covers the question at all. Every answer therefore cites pages and table cells, and when the passages do not hold the answer it says the report does not say, rather than guess.

Measured on the 20 gold questions, against reading the whole report in one prompt:

| Context given to the model | Correct, as written | Correct, paraphrased | Seconds per question |
| --- | --- | --- | --- |
| **Retrieved passages, hybrid Voyage 4 large + BM25 ×0.1 (E13b), model through the API** | **1.00** | **1.00** | **1.5–3** |
| Retrieved passages, hybrid EmbeddingGemma 2 (Phase 4), local model | 1.00 | 0.78 | 21 |
| The whole report (about 23,000 tokens), local model | 1.00 | 1.00 | 286–356 |

In Phase 4 every miss on the paraphrased questions was a passage the retriever did not find, answered with "the report does not say"; with Voyage embeddings and a light BM25 (E13b) none is missed. No answer gave a number that was not in its passages. Correctness, false abstention, citation precision and recall and numeric faithfulness are described in [`docs/evaluation.md`](docs/evaluation.md).

A question over several reports goes to a query graph (LangGraph, `esg.qa.graph`), because one search cannot bring the right table row of every report.
- **Facts from the database:** the graph reads the values from the database, with page and table cell. Code puts them in one unit and computes changes, rankings and sums; the model only phrases them.
- **Number check:** code checks every number of the answer against its sources. On a miss the model answers once more, and a miss that stays is marked.

On 17 questions across the five companies' latest reports (compare, trend, total and a future year no report holds), whose values come from the KPI store and were each confirmed on their table by a jury of three model families:

| | Correct | False "no answer" | Seconds per question |
| --- | --- | --- | --- |
| Retrieval chain over the five reports | 0.57 | 0.27 | 7.8 |
| **Query graph** | **1.00** | **0.00** | **3.6** |

Earlier, on 16 questions across NVIDIA's, Alphabet's and Amazon's reports with answers from hand-checked KPI tables (E17b, three runs), the graph answered 0.99 as written and 1.00 paraphrased, the chain 0.61 and 0.36.

On one report the chain is as accurate and two to three times faster, so it keeps those questions.

Both ways are one LangGraph graph (`esg.qa.flow`, [diagram](docs/langgraph_query_flow.png)): the question is understood first (a follow-up written out in full, an off-topic question answered without looking anything up), then answered over one report by searching and answering, or over several by the query graph, which runs inside it as a subgraph. The app streams each step as it ends (`POST /api/ask/stream`, server-sent events), so while a question is answered the page says what is being done: understanding the question, searching, writing the answer, checking every number.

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

Measured on 269 hand-annotated mentions on 12 pages of the five FY2025 reports ([`docs/evaluation.md`](docs/evaluation.md)):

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

Scored on the pilot report, three runs (E11, [`docs/evaluation.md`](docs/evaluation.md)):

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

The corpus is defined in [`data/manifest.csv`](data/manifest.csv): one row per report, with the source URL on the company's official website.

Five companies of the AI infrastructure chain, from the chips that compute to the cloud that serves, each with one yearly report covering environment, social and governance and holding its own data tables:

| Company | Role | Report series | Fiscal years |
| --- | --- | --- | --- |
| NVIDIA | compute chips | Sustainability / Corporate Responsibility Report | FY2021–FY2025 (ends late January) |
| AMD | compute chips | Corporate Responsibility Report ("2024-25" covers 2024) | 2021–2024 calendar years, FY2025 (ends late December) |
| Micron | memory | Sustainability Report (the "2026" report covers FY2025) | 2021–2023 calendar years, FY2024–FY2025 (ends late August) |
| Equinix | data centres | Sustainability Report | 2021–2025 (calendar year) |
| Amazon | cloud | Sustainability Report | 2021–2025 (calendar year) |

Each company's 2020 report is kept out of the catalogue to try the upload. Alphabet's 2026 Environmental Report (FY2025), an environment-only report from before the corpus changed, is kept to try the upload.

Each report records the fiscal year it covers and the year it was published as separate fields, since a report's title year often differs from both. The reports remain the property of their publishers; the pipeline downloads them from the official URLs and the repository does not redistribute them.

## Project structure

```text
├── web/              React web app (Vite + TypeScript)
├── configs/          company metadata and the list of pipeline stages
├── data/manifest.csv report catalogue (other data is produced by the pipeline)
├── docs/             architecture diagrams
├── eval/             hand-checked gold sets (KPIs, questions, entities)
├── src/esg/          Python package, one subpackage per pipeline stage
│   ├── ingestion/    manifest schema, download, register and validate stages
│   ├── parsing/      parse (Docling) and clean stages
│   ├── extraction/   KPI schema, rules, LLM mapper, checks and the kpi stage
│   ├── indexing/     chunking, retrievers and the index stage
│   ├── ner/          entity extraction, name cleaning and the entities stage
│   ├── summarization/ the summarize stage (topics, targets, number check)
│   ├── storage/      build_db stage (SQLite)
│   ├── qa/           answer chain, query graph (LangGraph) and the entry point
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

## Tech stack

| Area | Tools |
| --- | --- |
| Environment and quality | Python 3.12, uv, ruff, pytest, GitHub Actions |
| Data pipeline | `make pipeline` (stages as processes, at once where they can), httpx, pypdf |
| Document intelligence | Docling (parsing, table structure, figure classification); entity extraction by LLM (GLiNER, GLiNER-Relex and NuExtract3 compared) |
| LLM and storage | Qwen3.8 27B through OpenRouter (local Ollama as fallback), LangChain structured output, Pydantic, SQLite, MLflow |
| Retrieval and Q&A | ChromaDB, Voyage 4 large embeddings (via OpenRouter), BM25 (`bm25s`), weighted reciprocal rank fusion, a query graph in LangGraph |
| App | React, Vite, TypeScript (web UI); FastAPI (backend); pypdfium2 (page rendering) |
| Operations | Docker; Google Cloud Run *(planned)* |

## Roadmap

- [x] Report catalogue and ingestion pipeline
- [x] Document parsing with Docling
- [x] KPI extraction and structured store
- [x] Retrieval baseline and evaluation
- [x] Entity extraction and summarization
- [x] Query graph with LangGraph
- [x] Web app (React + FastAPI): ask, compare, report view, upload, Docker image
- [x] Scale-up to 25 reports: one series per company, tested on reports from outside the corpus
- [x] Phase 9 evaluation suite (E19, E24–E27): held-out jury KPI test, semantic QA quality & model tier, 25-report retrieval ablation, workflow vs. bounded agent, NER stability & jury silver set
- [x] Deeper RAG (E28–E30): a jury-checked retrieval set over all 25 reports, a reranker, chunking and vector store experiments, one LangGraph flow with streamed steps, conversations kept by a checkpointer, and tracing
- [ ] Deployment on Google Cloud Run, technical report and demo

## License

[MIT](LICENSE). The reports in the corpus remain the property of their publishers and are not covered by this license.
