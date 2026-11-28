# ESG Intelligence Assistant

Source-grounded analysis of corporate sustainability reports. Extract ESG metrics, compare companies across years and ask questions in plain language, with every number traced back to the page it came from.

[![CI](https://github.com/bunyamin-polat/esg-intelligence-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/bunyamin-polat/esg-intelligence-assistant/actions/workflows/ci.yml)

> **Status: early development.** The report catalogue and the ingestion pipeline are complete. Parsing, extraction and the app are in progress; see the [roadmap](#roadmap).

## Why

Sustainability reports run to a hundred pages or more, mix narrative with tables and charts, follow different fiscal calendars and name the same metric in different ways. Answering "how did Scope 1 emissions change over five years?" across several companies means hours of reading. ESG Intelligence Assistant turns these reports into a structured, verifiable knowledge base.

## Features

| | Feature | Status |
| --- | --- | --- |
| 📄 | **Single-report mode**: upload a PDF and get a summary, the ESG entities it mentions, its extracted KPIs and a chat scoped to that report | Planned |
| 📊 | **Multi-report mode**: a curated corpus of 25 reports from Microsoft, Alphabet, Apple, Amazon and NVIDIA (FY2021–2025) with side-by-side KPI charts, summaries and corpus-wide Q&A | Planned |
| 🔎 | **Source-grounded answers**: every value and answer cites its report and page; numbers come from a structured store, never from free-form LLM output | Planned |
| ⚙️ | **Reproducible data pipeline**: one command rebuilds the corpus from the report catalogue, with data validation | Available |

## How it works

Two layers: an offline **build** pipeline turns reports into rebuildable artifacts, and the **serve** layer answers questions from those artifacts at request time. Uploaded reports go through the same pipeline functions, one document at a time.

```mermaid
flowchart LR
    subgraph build["Build · offline · Airflow DAG"]
        M["Report catalogue"] --> D["Download"] --> R["Register + validate"] --> P["Parse · Docling"] --> C["Clean"]
        C --> N["Entities · GLiNER"]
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

Requirements: macOS or Linux, [uv](https://docs.astral.sh/uv/), `make` and `git`.

```bash
git clone https://github.com/bunyamin-polat/esg-intelligence-assistant.git
cd esg-intelligence-assistant

make setup      # create the Python 3.12 environment and the separate Airflow environment
make pipeline   # download, register and validate the 25 reports (~1 min)
make help       # list every command
```

`make pipeline` runs the stages in order from the terminal. Reports already on disk are not downloaded again, so a second run takes seconds.

## Pipeline UI (Airflow)

The same stages also run as an Airflow DAG, `esg_pipeline`, with a live view of every run. `make setup` installs Airflow into its own environment under `.airflow/`, so it never mixes with the project's dependencies.

```bash
make airflow       # start Airflow in the background (if needed) and trigger esg_pipeline
make airflow-stop  # stop the background Airflow
```

`make airflow` returns your terminal immediately: if Airflow is not running yet it starts `airflow standalone` in the background, re-syncs the DAG and triggers a run of `esg_pipeline`. The DAG has no schedule, so run `make airflow` again after changing code or data to trigger a new run. Open `http://localhost:8080/dags/esg_pipeline` and log in with `admin` / `admin` to watch tasks in the **Graph** view, compare past runs in the **Grid** view and click any task to read its logs. The UI listens on localhost only.

## Data

The corpus is defined in [`data/manifest.csv`](data/manifest.csv): one row per report, with the source URL on the company's official website.

| Company | Report series | Fiscal years |
| --- | --- | --- |
| Microsoft | Environmental Sustainability Report | FY2021–FY2025 (July–June) |
| Alphabet | Environmental Report | 2021–2025 (calendar year) |
| Apple | Environmental Progress Report | FY2021–FY2025 (ends late September) |
| Amazon | Sustainability Report | 2021–2025 (calendar year) |
| NVIDIA | Sustainability / Corporate Responsibility Report | FY2021–FY2025 (ends late January) |

Each report records the fiscal year it covers and the year it was published as separate fields, since a report's title year often differs from both. The reports remain the property of their publishers; the pipeline downloads them from the official URLs and the repository does not redistribute them.

## Project structure

```text
├── configs/          company metadata: fiscal calendars, aliases, report sources
├── data/manifest.csv report catalogue (other data is produced by the pipeline)
├── docs/             architecture diagrams
├── orchestration/    Airflow DAG that runs the pipeline stages
├── src/esg/          Python package, one subpackage per pipeline stage
│   └── ingestion/    manifest schema, download, register and validate stages
├── tests/            unit tests
├── params.yaml       pipeline parameters
└── Makefile          entry point for every command
```

## Development

```bash
make check          # lint (ruff) and unit tests (pytest), the same checks CI runs
make validate-data  # cross-check catalogue, downloaded PDFs and registry
```

Commits follow [Conventional Commits](https://www.conventionalcommits.org/). CI runs `make check` on every push and pull request.

## Tech stack

| Area | Tools |
| --- | --- |
| Environment and quality | Python 3.12, uv, ruff, pytest, GitHub Actions |
| Data pipeline | Apache Airflow, httpx, pypdf |
| Document intelligence *(planned)* | Docling, GLiNER |
| LLM and retrieval *(planned)* | Qwen3.5 (local, via Ollama), LangChain, LangGraph, ChromaDB, BM25, SQLite |
| App and operations *(planned)* | Streamlit, Plotly, MLflow, Docker, Google Cloud Run |

## Roadmap

- [x] Report catalogue and ingestion pipeline
- [ ] Document parsing with Docling
- [ ] KPI extraction and structured store
- [ ] Retrieval baseline and evaluation
- [ ] Entity extraction and summarization
- [ ] Query graph with LangGraph
- [ ] Streamlit app: single- and multi-report modes
- [ ] Deployment on Google Cloud Run

## License

[MIT](LICENSE). The reports in the corpus remain the property of their publishers and are not covered by this license.
