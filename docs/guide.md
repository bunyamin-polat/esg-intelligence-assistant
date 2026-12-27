# Guide

How to use, run and change the app. How it works inside, why each part is the way it is and what was
measured is in the [technical report](technical-report.md); every experiment is in
[`evaluation.md`](evaluation.md).

## The app

A library on the left lists the reports that are ready. The ones ticked there are what Ask and Compare
work on.

- **Ask:** a conversation with the ticked reports.
  - Each answer lists its sources as cards. A card opens the page with the table cell or passage framed.
  - Under the answer stands whether every number was found in its sources, and any that was not.
  - "How it was calculated" shows the values code converted, ranked or added.
  - **Ask the jury** has three models of other families (GPT, Gemini, Claude) check each claim against the text the answer was given. A verdict holds when two agree. It costs $0.03–0.04; asked again about the same answer, it costs nothing.
- **Compare:** one KPI on one chart, a line per company.
  - Each year comes from the company's newest report that gives it. A value a later report restated is marked ↺, a value with a warning ⚠.
  - The values are drawn on a log scale, or as the change since the first year all companies give.
  - A click on a point opens its cell on the page.
- **Reports:** the catalogue by company. "Add" downloads a report from its company's site and builds it. Its time and cost are shown first, measured on the reports already built: about 3–7 s and $0.002–0.006 a page. Reports are built one at a time.
- **A report's page:** its KPIs with their change, a summary on eight topics, the entities it names and its targets, beside a conversation with that report.
- **Upload a report:** any company's PDF. The app checks whether it is already in the library, suggests the company, year and title for you to confirm, and builds it with the same pipeline.
- **Remove a report:** from its page. An upload goes as a whole; a catalogue report loses only what was built for it and can be added again.

### Which reports it reads

- **English reports with a text layer.** A scanned PDF is refused with that reason (no OCR). A report in another language gets a note before it is built.
- **Numbers as US reports write them:** "12,952" and "1,234.5". A report that writes "1.234,5" gets no KPIs rather than wrong ones, and its page says why. Its questions, entities and summary still work.
- **KPIs from tables and bar charts.** A chart is read when it prints its values. Years are read as "2025", "FY25" or "FY2025", units as [`configs/kpi_schema.yaml`](../configs/kpi_schema.yaml) lists them. What cannot be read safely gives no value.

## Running it

```bash
make app           # the app on http://localhost:8000
make pipeline      # build every report: the library's 15 and the 10 the tests read (~2.5 h, ~$7)
```

To work on the app:

```bash
make api             # the backend on http://localhost:8000 (endpoints at /api/docs)
npm ci --prefix web  # once
make web             # the web app with hot reload on http://localhost:5173
```

`make pipeline` skips finished work and goes on when a report fails, naming it at the end. A stage can be run on some reports only:

```bash
uv run python -m esg.parsing.parse --docs amd_fy2025_crr nvidia_fy2025_sr
```

### In Docker

One image holds the app and the pipeline. Data, model downloads and secrets stay outside it. The image uses the CPU only, since Docker on macOS cannot reach the Apple GPU.

```bash
make docker-build && make docker-run   # the app on http://localhost:8000, ./data mounted, .env passed
docker compose up --build              # the app, and the MLflow UI on http://localhost:5001
```

## Models

Every LLM step uses the model in the `llm` line of [`configs/models.yaml`](../configs/models.yaml), by default `openrouter:qwen/qwen3.8-27b`. It can also name:
- **another OpenRouter model:** `openrouter:<id>`;
- **a model [Ollama](https://ollama.com) serves on your computer,** offline: `ollama:qwen3.8:27b` (about 18 GB);
- **a model on an OpenAI-compatible server of your own:** `<server>:<model id>`, with the server listed under `servers`.

The embedding model is set under `retrieval` (offline: `ollama:embeddinggemma-2:740m`), the reranker under `retrieval_rerank` (offline: `none`). A changed model is not measured yet: build the reports with `make pipeline`, then score it with `make eval`.

`answer_cache.use: false` switches off the cache that serves a question asked before.

## Where things are

```text
├── web/              the React web app (Vite + TypeScript)
├── src/esg/          the Python package, one subpackage per stage
│   ├── ingestion/    the catalogue: download, register, validate, upload, remove
│   ├── parsing/      parse (Docling) and clean
│   ├── extraction/   KPIs: schema, the LLM row mapper, reading and checking the values
│   ├── ner/          entities
│   ├── summarization/ summaries and targets
│   ├── indexing/     chunks, search and reranker
│   ├── storage/      the SQLite database and its queries
│   ├── qa/           questions: the LangGraph flow, the number check, the cache, the jury
│   ├── api/          the FastAPI backend
│   └── eval/         scoring against the reference sets
├── configs/          models, KPI schema, companies, stages, limits of the quality gate
├── prompts/          the LLM prompts, one file per version
├── eval/             the reference sets
├── data/             manifest.csv, the catalogue; everything else is built and not versioned
└── Makefile          every command (make help)
```

The build writes each stage's output under `data/processed/`, the search index to `data/index/` and the database to `data/db/esg.db`. The app keeps its own files (cache, conversations, jury verdicts) in `data/app/` and uploads in `data/uploads/`.

## Changing it

```bash
make check          # lint and tests, as in CI
make check-web      # the web app's lint, types, tests and build
make eval           # the quality gate (~10 min, ~$0.2); eval-full adds the questions a jury judges
make mlflow         # browse the experiment runs on http://localhost:5001
make experiments    # write experiments.md from the runs
make diagrams       # draw the diagrams from their .mmd files
```

A changed prompt, setting or stage marks the outputs it affects as out of date, and the next `make pipeline` builds them again. Where the change leaves the outputs as they are, `make restamp STAGE=<stage>` accepts them.

Commits follow [Conventional Commits](https://www.conventionalcommits.org/).

**Traces.** `ESG_TRACING=1 make app` traces every question in MLflow (experiment `qa_traces`): each step with its time, the passages found, the model calls and their tokens.
