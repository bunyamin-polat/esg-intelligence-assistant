# ESG Intelligence Assistant

Source-grounded analysis of corporate sustainability reports. Extract ESG metrics, compare companies across years and ask questions in plain language, with every number traced back to the page it came from.

[![CI](https://github.com/bunyamin-polat/esg-intelligence-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/bunyamin-polat/esg-intelligence-assistant/actions/workflows/ci.yml)

> **Status: early development.** The report catalogue, the ingestion pipeline, document parsing and KPI extraction (on the pilot report) are in place. Retrieval, Q&A and the app are in progress; see the [roadmap](#roadmap).

## Why

Sustainability reports run to a hundred pages or more, mix narrative with tables and charts, follow different fiscal calendars and name the same metric in different ways. Answering "how did Scope 1 emissions change over five years?" across several companies means hours of reading. ESG Intelligence Assistant turns these reports into a structured, verifiable knowledge base.

## Features

| | Feature | Status |
| --- | --- | --- |
| 📄 | **Single-report mode**: upload a PDF and get a summary, the ESG entities it mentions, its extracted KPIs and a chat scoped to that report | Available (web app; about 10–25 s a page to build) |
| 📊 | **Multi-report mode**: a curated corpus of 25 reports from NVIDIA, AMD, Micron, Equinix and Amazon (FY2021–2025), each covering environment, social and governance in one report, with side-by-side KPI charts, summaries and corpus-wide Q&A | Available in the web app for the processed reports; the whole corpus is next |
| 🔎 | **Source-grounded answers**: every value and answer cites its report and page; across reports, numbers come from the structured store and are computed by code, never by the LLM | Available (three FY2025 reports, evaluated) |
| 🧾 | **Document parsing**: each report becomes headings, paragraphs, tables (cell by cell), chart text and text set on photos (KPI callouts, certificates), every element tied to its original page and position; navigation menus, page headers and footers and decorative images are dropped | Available (pilot report; checked on each company's latest report) |
| 🧮 | **KPI extraction**: ten core environmental metrics (Scope 1, Scope 2 market- and location-based, Scope 3, energy use, renewable electricity share, water withdrawal and consumption, waste generated and its diversion rate) read from report tables. An LLM names the metric each table row reports; code reads every number, year and unit from the cell, and plausibility checks flag doubtful values | Available (pilot report) |
| 🔍 | **Retrieval**: each report is split into section chunks, with every table row written as a sentence ("Scope 1: FY25 12,952; FY24 11,896"); a hybrid search (BM25 + embeddings) finds the passages a question needs, chosen by experiment | Available (pilot report, evaluated) |
| 🏷️ | **Named entities**: the organizations and initiatives, standards and certifications, people and roles, places, products, materials and technologies a report names, each with the pages it appears on. An LLM reads every page, chosen by experiment over GLiNER, NuExtract and asking fixed questions | Available (pilot report, evaluated) |
| 📝 | **Report summaries**: every report on the same template: the KPIs of its year, then per topic (climate, energy, water, circularity, nature, supply chain, people, governance) the current state and the targets in bullets with their pages, a targets table and the standards it names. Every number is checked against the cited pages | Available (pilot report, evaluated) |
| ⚙️ | **Reproducible data pipeline**: one command rebuilds the corpus from the report catalogue, with data validation | Available |

## How it works

Two layers: an offline **build** pipeline turns reports into rebuildable artifacts, and the **serve** layer answers questions from those artifacts at request time. Uploaded reports go through the same pipeline functions, one document at a time.

```mermaid
flowchart LR
    subgraph build["Build · offline · Airflow DAG"]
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
    subgraph serve["Serve · runtime · Streamlit + LangGraph"]
        Q["Question"] --> G["Query graph"] --> A["Answer + citations"]
        U["Uploaded PDF"] --> F["Same pipeline functions, one document"]
    end
    DB --> G
    V --> G
```

## Quickstart

Requirements: macOS or Linux, [uv](https://docs.astral.sh/uv/), `make` and `git`. The LLM stages (KPIs, entities, answers) and the embeddings run through [OpenRouter](https://openrouter.ai): copy `.env.example` to `.env` and set `OPENROUTER_API_KEY` (a key with a credit limit; a full pilot run costs a few cents). To run offline instead, install [Ollama](https://ollama.com), pull `qwen3.8:27b` (about 18 GB) and `embeddinggemma-2:740m`, and name those models in [`configs/`](configs/).

```bash
git clone https://github.com/bunyamin-polat/esg-intelligence-assistant.git
cd esg-intelligence-assistant

make setup      # create the Python 3.12 environment (with Docling, ~1.5 GB) and the Airflow environment
make pipeline   # download, register and validate the 25 reports; parse, clean and extract the pilot's KPIs into SQLite
make help       # list every command
```

`make pipeline` runs the stages listed in [`configs/pipeline.yaml`](configs/pipeline.yaml) in order. Finished work is skipped: reports already on disk are not downloaded again, and a report is parsed again only when its PDF, the Docling version or the parse options change. The first run downloads Docling's models once; parsing the 40-page pilot report takes under a minute on an Apple M1 Max.

Parsed reports land in `data/processed/`: `docling/` holds Docling's lossless output, `clean/` the kept elements as JSONL (one element per line with its page, bounding box and section), the data figures, and a Markdown view with page markers for reading.

KPIs land in `data/processed/kpi/` (one observation per line, with its source page, table cell and flags) and in the SQLite database `data/db/esg.db`, which the app reads.

For question answering, the `index` stage writes each report's chunks to `data/processed/chunks/` (one chunk per line, with its pages, elements and boxes) and their embeddings to a ChromaDB store in `data/index/`. The embedding model is named in [`configs/models.yaml`](configs/models.yaml). A report is indexed again only when its clean output, the retrieval settings or the chunking code change.

The pipeline processes the reports listed under `active_docs` in [`params.yaml`](params.yaml). To parse other reports without changing that list, name them:

```bash
uv run python -m esg.parsing.parse --docs amd_fy2025_crr amazon_fy2025_sr
uv run python -m esg.parsing.clean --docs amd_fy2025_crr amazon_fy2025_sr
```

## Pipeline UI (Airflow)

The same stages also run as an Airflow DAG, `esg_pipeline`, with a live view of every run. `make setup` installs Airflow into its own environment under `.airflow/`, so it never mixes with the project's dependencies.

```bash
make airflow       # start Airflow in the background (if needed) and trigger esg_pipeline
make airflow-stop  # stop the background Airflow
```

`make airflow` returns your terminal immediately: if Airflow is not running yet it starts `airflow standalone` in the background, re-syncs the DAG and triggers a run of `esg_pipeline`. The DAG has no schedule, so run `make airflow` again after changing code or data to trigger a new run. Open `http://localhost:8080/dags/esg_pipeline` and log in with `admin` / `admin` to watch tasks in the **Graph** view, compare past runs in the **Grid** view and click any task to read its logs. The UI listens on localhost only.

## Report view

The first page of the app: a report's summary, KPIs and named entities beside its PDF page, each linked to where it was found.

```bash
make app  # http://localhost:8502
```

Choose a report in the sidebar and filter by topic or year. Select a row of the KPI table: the page opens with the KPI's cell framed in red and the page's other KPI cells tinted. Beside the page, the value is shown as reported, in the standard unit, with its row label, cell text, footnote marker and boundary. A value a plausibility check flagged, or one that covers several metrics (two metrics the report gives as one number), carries a warning, so you know where to look first. Check values such as the Scope 1 and 2 total only serve to validate the KPIs: they stay hidden unless you switch them on. The numbers come from the SQLite database `make pipeline` builds, never from the LLM.

The Summary tab opens first. Under the report's title and period come its KPIs for the report's own year, read from the database, then each topic's bullets on the current state and the targets, the targets table (goal, level, base year, deadline, status, progress) and the standards the report names. Each bullet ends with its pages, and ⚠ marks a number not found on them; pick a cited page beside the text to read it. The bullets are written by a language model and say so.

The Entities tab lists the report's entities in groups: standards and certifications, organizations and initiatives, people and roles, places, and products, materials and technologies. Each shows the pages it appears on and what the report says about it, in a few words the model wrote from the page (marked as not checked by hand). Select one: every occurrence of its name on the page is framed.

## Web app

A React app (`web/`, Vite + TypeScript) on a FastAPI backend (`src/esg/api/`), built in Phase 7. The backend only wraps functions the pipeline and the query graph already have, so a number shown in the app is the one in the database.

A report library on the left sets what Ask and Compare work on: each processed report is a card with a checkbox, and a card opens the report. The other reports of the catalogue are listed on request, each with "Process".

- **Ask (the start page):** a conversation with the reports in scope.
  - Example questions are worded for the companies in scope.
  - Each answer lists its sources as cards: the report, the page and what it says. A card opens the page with the cell or passage framed. Values the app converted, ranked or added sit under "How it was calculated".
  - The answer says whether every number was found in its sources, and an answer about a metric links to it on the Compare chart.
  - With one report in scope, a panel shows the report, its key figures, the standards it names and the yearly values of the metric asked about last.
- **A report:** tabs beside a conversation with that report.
  - **Overview:** its period, E/S/G coverage, four KPIs of the year with the change, four highlights from its summary, the standards it names and its targets in one line ("6 targets · 3 achieved · 2 new").
  - **Topics, KPIs, Entities and Targets** each have a tab; entities can be filtered.
- **Compare:** a KPI of the companies in scope on one chart, by year.
  - **Two views:** the values on a log scale, or each company's change since the first year they all report.
  - **Metrics list:** each metric says in how many of the reports it has a value.

  Selecting a point or a value opens its cell on the page.
- **Add a report:** upload a PDF.
  - The app first checks whether the report is already in the library (same file, or the same text on its first pages).
  - It suggests the company, year, period and title from the cover; the user confirms them.
  - The pipeline's own stages then build it in the background, one report at a time, and the screen follows each stage. It takes about 10–25 seconds a page.
  - A company outside the five is added too. Uploaded reports and companies are kept under `data/uploads/`, apart from the curated catalogue.

```bash
make api           # backend on http://localhost:8000 (endpoints at /api/docs)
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

## Report Inspector

A small Streamlit app to see what the pipeline kept from a report, page by page.

```bash
make inspector  # http://localhost:8501
```

The left side shows the PDF page with the tables and data figures highlighted in a translucent colour; click one to select it, and its cells or the text inside the figure appear beside the page. Headings, text, list items, captions and footnotes stay in the data for search and Q&A: switch them on from the sidebar to inspect them, and open the developer view for the full list of a page's elements. The Tables and Figures tabs list every table and data figure in the report and jump to its page. Pages are rendered on demand, about 10–20 ms each, so even a 30 MB report opens instantly. The same rendering will highlight sources in the app.

## KPI extraction

Each report table goes through three steps:

1. **The LLM names the metrics.** It is told which row reports which metric, reading group rows the way a person does ("Market-based" under "Scope 2 emissions" is Scope 2, market-based). It never writes a number.
2. **Code reads the values.** Every number, year and unit comes from the cell, and units are converted through the table in [`configs/kpi_schema.yaml`](configs/kpi_schema.yaml). A table the parser broke is rebuilt from the PDF's own words.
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

```bash
make eval-kpi                                                  # score the chosen method on the development sets, logged to MLflow
uv run python -m esg.eval.kpi --method llm_mapper --split test  # the held-out test set
uv run python -m esg.eval.kpi --method llm_mapper --model qwen3:4b-instruct  # another Ollama model
```

## Retrieval

Questions are answered from passages of the report, found by a hybrid search led by meaning:

1. **Chunks.** The report is split by section (up to about 380 words), and every table row becomes a chunk of its own, written as a sentence with its group and years: "GHG Emissions (MT CO2e) › Scope 1: FY25 12,952; FY24 11,896; FY23 9,672". A table the parser broke is rebuilt from the PDF's words first.
2. **Search.** An embedding model (Voyage 4 large, through OpenRouter, vectors stored in ChromaDB) ranks the chunks by meaning and BM25 by the question's words. Reciprocal rank fusion merges the two, with BM25 at a tenth of the embeddings' weight (E13b): at equal weight, word matches pulled the wrong chunks up for questions asked in a user's own words.

The setup was chosen by experiment, scored against 20 hand-checked questions about the pilot report. Each question was asked as written and again in a user's own words. Word matching collapses on the paraphrased questions. A small local embedding model needed BM25 beside it (E6), but a strong one does better alone (E13):

| Retriever (section chunks, table rows) | Recall@5, as written | Recall@5, paraphrased | Evidence within the answer's 1,500 words, paraphrased |
| --- | --- | --- | --- |
| BM25 | 0.91 | 0.53 | — |
| Hybrid, EmbeddingGemma 2 (E6) | 1.00 | 0.62 | 0.79 |
| Hybrid, Voyage 4 large, BM25 at equal weight (E13) | 1.00 | 0.66 | 0.79 |
| **Hybrid, Voyage 4 large, BM25 at weight 0.1 (E13b)** | 0.94 | **0.86** | **1.00** |

Chunking, retrievers, table forms, embedding models and the metrics (recall@k, MRR, context precision and recall) are described in [`docs/evaluation.md`](docs/evaluation.md).

```bash
make eval-retrieval  # score every chunking and retriever on the QA gold set, logged to MLflow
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

On 16 questions across the NVIDIA, Alphabet and Amazon reports, with answers computed from their hand-checked KPI tables (E17b, three runs):

| | Correct, as written | Correct, paraphrased | Seconds per question |
| --- | --- | --- | --- |
| Retrieval chain over the three reports | 0.61 | 0.36 | 4.3 |
| **Query graph** | **0.99** | **1.00** | **4.4** |

On one report the chain is as accurate and two to three times faster, so it keeps those questions (`esg.qa.ask`).

```bash
make eval-qa  # answer the gold questions and score the answers, logged to MLflow
uv run python -m esg.eval.corpus --runs 3            # chain and graph on questions across reports
uv run python -m esg.qa.graph "Which of NVIDIA, Alphabet and Amazon emitted the most Scope 1?"
make eval     # quality gate: fails when retrieval or answers fall below configs/eval_thresholds.yaml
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
uv run python -m esg.eval.profile  # E9: fixed questions against reading every page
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

Each company's 2020 report is kept out of the catalogue to try the upload. Alphabet's 2026 Environmental Report (FY2025), processed before the corpus changed, stays as an extra report until the questions across reports are rebuilt.

Each report records the fiscal year it covers and the year it was published as separate fields, since a report's title year often differs from both. The reports remain the property of their publishers; the pipeline downloads them from the official URLs and the repository does not redistribute them.

## Project structure

```text
├── app/              Streamlit apps (report view, Report Inspector)
├── web/              React web app (Vite + TypeScript)
├── configs/          company metadata and the list of pipeline stages
├── data/manifest.csv report catalogue (other data is produced by the pipeline)
├── docs/             architecture diagrams
├── eval/             hand-checked gold sets (KPIs, questions, entities)
├── orchestration/    Airflow DAG that runs the pipeline stages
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

## Tech stack

| Area | Tools |
| --- | --- |
| Environment and quality | Python 3.12, uv, ruff, pytest, GitHub Actions |
| Data pipeline | Apache Airflow, httpx, pypdf |
| Document intelligence | Docling (parsing, table structure, figure classification); entity extraction by LLM (GLiNER, GLiNER-Relex and NuExtract3 compared) |
| LLM and storage | Qwen3.8 27B through OpenRouter (local Ollama as fallback), LangChain structured output, Pydantic, SQLite, MLflow |
| Retrieval | ChromaDB, Voyage 4 large embeddings (via OpenRouter), BM25 (`bm25s`), weighted reciprocal rank fusion; LangGraph *(planned)* |
| App | Streamlit, pypdfium2 (page rendering); Plotly *(planned)* |
| Operations *(planned)* | Docker, Google Cloud Run |

## Roadmap

- [x] Report catalogue and ingestion pipeline
- [x] Document parsing with Docling
- [x] KPI extraction and structured store
- [x] Retrieval baseline and evaluation
- [x] Entity extraction and summarization
- [x] Query graph with LangGraph
- [x] Web app (React + FastAPI): ask, compare, report view, upload, Docker image
- [ ] Deployment on Google Cloud Run

## License

[MIT](LICENSE). The reports in the corpus remain the property of their publishers and are not covered by this license.
