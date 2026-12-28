<div align="center">

<img src="docs/assets/logo.svg" width="72" height="72" alt="">

# ESG Intelligence Assistant

**Ask sustainability reports your questions, and check every answer.**

ESG reports become numbers you can compare and answers you can verify: every value and every
claim points to the page and table cell it came from.

[![CI](https://github.com/bunyamin-polat/esg-intelligence-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/bunyamin-polat/esg-intelligence-assistant/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-0F766E.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB.svg?logo=python&logoColor=white)
![Node.js 22](https://img.shields.io/badge/node.js-22-5FA04E.svg?logo=nodedotjs&logoColor=white)

[Features](#features) · [Quickstart](#quickstart) · [How it works](#how-it-works) · [Results](#results) · [Tech stack](#tech-stack) · [Guide](docs/guide.md)

</div>

```text
You      Which of NVIDIA and AMD reported higher Scope 1 emissions in their latest year?

Answer   AMD reported higher Scope 1 emissions in their latest year (FY2025):
         AMD 13,586 mtCO2e versus NVIDIA 12,952 MT CO2e.
         ✓ every number found in its sources

Sources  AMD 2025-26 Corporate Responsibility Report, p. 100 · table cell
         NVIDIA FY25 Sustainability Report, p. 29 · table cell

Jury     3 of 3 supported (GPT · Gemini · Claude) · $0.04
```

## Features

- **Ask in plain language.** Hold a conversation with one report or many. Every answer cites its pages and table cells. A source opens the PDF page with the cell framed.
- **Compare companies over the years.** Put a KPI of every company in scope on one chart. Values a later report restated are marked, with what the older report said.
- **Read any report the same way.** Each report gets a summary on one template: the year's KPIs, eight topics (climate to governance), its targets with their status, and the standards it names.
- **Seven core KPIs from the tables.** Scope 1, 2 (market-based) and 3, energy, renewable electricity share, injury rate and women in the workforce. Everything else, such as water, waste or governance, is answered from the text. An LLM says which row holds which metric; code reads every number, year and unit from the cell and checks it.
- **Build the library you need.** Pick from a catalogue of 15 reports of three chip companies (NVIDIA, AMD and Micron, FY2021–2025), or upload any company's PDF.
- **Check any answer.** "Ask the jury" has three model families check each claim against the sources.
- **Your models, your key.** Runs through OpenRouter by default, offline through Ollama, or on an OpenAI-compatible server of your own.

## Quickstart

You need macOS or Linux, [uv](https://docs.astral.sh/uv/), `make`, `git`, [Node.js](https://nodejs.org) 22, 16 GB of memory and an [OpenRouter](https://openrouter.ai) key (set a credit limit on it).

```bash
git clone https://github.com/bunyamin-polat/esg-intelligence-assistant.git
cd esg-intelligence-assistant
make setup               # the Python 3.12 environment (Docling included, ~1.5 GB)
cp .env.example .env     # then set OPENROUTER_API_KEY in .env
make app                 # http://localhost:8000
```

The app opens on the **Reports** page. Pick the companies or reports you want. Each one is downloaded from its company's site and built on your computer, one at a time. A typical 84-page report takes about 5 minutes and $0.30, and the page shows each estimate before you add it. `make pipeline` builds them all at once, with the 10 reports of Amazon and Equinix that the tests read (about 2.5 hours and $7).

<details>
<summary><b>Other ways to run it</b></summary>

```bash
make docker-build && make docker-run   # the app in one image, ./data mounted, .env passed
docker compose up --build              # the app and the MLflow UI (http://localhost:5001), in containers
make api                               # backend only, endpoints at http://localhost:8000/api/docs
make web                               # the web app with hot reload on http://localhost:5173 (npm ci --prefix web once)
```

The `llm` line of [`configs/models.yaml`](configs/models.yaml) names the model of every LLM step. By default that is `openrouter:qwen/qwen3.8-27b`. It can also name `ollama:<model>` to run offline, or `<server>:<model>` for a server of your own listed under `servers`. See [Models](docs/guide.md#models).

</details>

## How it works

<p align="center"><img src="docs/architecture.png" width="760" alt="Architecture: reports are built offline into a knowledge base; questions are answered from it at request time; a jury of three model families checks the results"></p>

1. **Built once, offline.** `make pipeline` reads each report with Docling: text, tables and the position of every element on its page. KPIs, entities, a summary and a search index are then built from the clean report at the same time. The results go into SQLite and ChromaDB.
2. **Answered at request time.** A question is first written out in full, so a follow-up stands on its own.
   - **Two lookups at once:** a LangGraph query graph takes the values and the companies' targets the question needs from SQLite, while a hybrid search (Voyage embeddings + BM25, then a reranker) finds passages.
   - **Numbers by code:** changes, rankings and sums are computed by code. The model phrases the answer and cites the pages.
   - **Every answer:** code checks each number it writes against the text the model was given, and names any it cannot find.
3. **Checked by a jury.** Reference sets and quality checks come from three model families (GPT, Gemini, Claude), two of which must agree. None of them is of the app's own model family (Qwen).

Violet cards are LLM steps (a fixed prompt and a schema), amber ones storage. KPIs are read from the table cells by code. Across reports, the numbers come from the database and are computed by code; the model phrases and cites them. More in the [technical report](docs/technical-report.md) and the [query flow](docs/langgraph_query_flow.png).

## Results

Each choice was made by experiment against measured alternatives. To see how far it carries beyond three companies, it is also tested on reports the app does not list, of Amazon, Equinix, Alphabet, Intel and Nestlé. The experiments (E1–E41) are listed with their decisions in [`docs/experiments.md`](docs/experiments.md).

| What | Result | Measured on |
| --- | --- | --- |
| KPI extraction | **F1 0.95 blind**, no wrong value; every gold value right after general rules for the errors it showed | 68 values of today's KPIs in tables of AMD, Micron, Equinix (listed by a jury) and Amazon (checked by hand) (E24, E36) |
| KPI extraction, new companies | Blind, **23 of 39** values complete: 23 of 26 in tables with years, none of the 13 that stand in charts or in a table without years. One report's figures for its climate target passed for the whole company's. The first blind test, before the model located names and units itself, gave 5 of 54 | KLA, onsemi, GlobalFoundries and Skyworks, read once (E40); before: Texas Instruments, Qualcomm and Broadcom (E39) |
| Social KPIs | **F1 0.84 blind**, no wrong value; every gold value right after general rules | blind on 51 values in 7 reports, listed by a jury, with a third metric since dropped (E33) |
| Answers across reports | **17 of 17** correct in three runs, vs 0.95 for plain retrieval with the same search (0.57 before the reranker) | KPI questions over the latest reports of the three companies and of Amazon and Equinix, drafted from the same KPI store the query graph reads (E36) |
| Answers on one report | **20 of 20** correct, also when reworded | hand-checked questions on one report (E13b) |
| Retrieval | **98.5 %** of reworded questions find their evidence | 68 questions over 25 reports of five companies, with the reranker (E28) |
| Answer faithfulness | **37 of 37** answers of the app's setup fully supported | jury of three model families, claim by claim (E19); 185 of 199 with the setups it was compared with |
| Entities | **F1 0.87**, vs 0.50 for a dictionary | 235 hand-annotated mentions in three reports, mean of three runs; the prompt was tuned on them |
| Summaries | **92 %** of bullets supported, 99 % of numbers found | jury of three, three runs on the pilot report (E11) |

## Tech stack

<table>
  <tr>
    <th align="left">Documents and data</th>
    <td align="center" width="84"><img src="docs/assets/stack/python.svg" width="44" alt=""><br><sub>Python</sub></td>
    <td align="center" width="84"><img src="docs/assets/stack/uv.svg" width="44" alt=""><br><sub>uv</sub></td>
    <td align="center" width="84"><img src="docs/assets/stack/docling.svg" width="44" alt=""><br><sub>Docling</sub></td>
    <td align="center" width="84"><img src="docs/assets/stack/pydantic.svg" width="44" alt=""><br><sub>Pydantic</sub></td>
    <td align="center" width="84"><img src="docs/assets/stack/sqlite.svg" width="44" alt=""><br><sub>SQLite</sub></td>
    <td></td>
    <td></td>
  </tr>
  <tr>
    <th align="left">LLMs and retrieval</th>
    <td align="center"><img src="docs/assets/stack/qwen.svg" width="44" alt=""><br><sub>Qwen3.8 27B</sub></td>
    <td align="center"><img src="docs/assets/stack/openrouter.svg" width="44" alt=""><br><sub>OpenRouter</sub></td>
    <td align="center"><img src="docs/assets/stack/langchain.svg" width="44" alt=""><br><sub>LangChain</sub></td>
    <td align="center"><img src="docs/assets/stack/langgraph.svg" width="44" alt=""><br><sub>LangGraph</sub></td>
    <td align="center"><img src="docs/assets/stack/voyage.svg" width="44" alt=""><br><sub>Voyage AI</sub></td>
    <td align="center"><img src="docs/assets/stack/chroma.svg" width="44" alt=""><br><sub>ChromaDB</sub></td>
    <td align="center"><img src="docs/assets/stack/ollama.svg" width="44" alt=""><br><sub>Ollama</sub></td>
  </tr>
  <tr>
    <th align="left">App</th>
    <td align="center"><img src="docs/assets/stack/fastapi.svg" width="44" alt=""><br><sub>FastAPI</sub></td>
    <td align="center"><img src="docs/assets/stack/react.svg" width="44" alt=""><br><sub>React</sub></td>
    <td align="center"><img src="docs/assets/stack/typescript.svg" width="44" alt=""><br><sub>TypeScript</sub></td>
    <td align="center"><img src="docs/assets/stack/vite.svg" width="44" alt=""><br><sub>Vite</sub></td>
    <td align="center"><img src="docs/assets/stack/vitest.svg" width="44" alt=""><br><sub>Vitest</sub></td>
    <td></td>
    <td></td>
  </tr>
  <tr>
    <th align="left">Quality and operations</th>
    <td align="center"><img src="docs/assets/stack/mlflow.svg" width="44" alt=""><br><sub>MLflow</sub></td>
    <td align="center"><img src="docs/assets/stack/pytest.svg" width="44" alt=""><br><sub>pytest</sub></td>
    <td align="center"><img src="docs/assets/stack/ruff.svg" width="44" alt=""><br><sub>Ruff</sub></td>
    <td align="center"><img src="docs/assets/stack/github-actions.svg" width="44" alt=""><br><sub>GitHub Actions</sub></td>
    <td align="center"><img src="docs/assets/stack/docker.svg" width="44" alt=""><br><sub>Docker</sub></td>
    <td align="center"><img src="docs/assets/stack/mermaid.svg" width="44" alt=""><br><sub>Mermaid</sub></td>
    <td></td>
  </tr>
  <tr>
    <th align="left">The jury</th>
    <td align="center"><img src="docs/assets/stack/openai.svg" width="44" alt=""><br><sub>GPT</sub></td>
    <td align="center"><img src="docs/assets/stack/gemini.svg" width="44" alt=""><br><sub>Gemini</sub></td>
    <td align="center"><img src="docs/assets/stack/claude.svg" width="44" alt=""><br><sub>Claude</sub></td>
    <td></td>
    <td></td>
    <td></td>
    <td></td>
  </tr>
</table>

## Good to know

- **English reports, US number format.** KPI tables are read as "12,952" and "1,234.5". A report that writes "1.234,5" gets no KPIs rather than wrong ones, and its page says why. Scanned pages without a text layer are not read (no OCR).
- **Values as reported.** The figures are what each company reports about itself, shown with the report and page they come from, not verified facts.
- **Calculated numbers.** Code computes the changes, rankings and sums of the seven KPIs. A change of a value outside them, such as water use or energy per revenue, is worked out by the model on one report and shown under ⚠ as not found in its sources, even when the calculation is right.
- **Memory.** Docling needs 9–13 GB on a report's heaviest pages, so the app builds one report at a time.
- **The reports** stay the property of their publishers. The app downloads them from the companies' own sites ([`data/manifest.csv`](data/manifest.csv)), and this repository does not redistribute them.

## Development

```bash
make check        # lint and tests, as in CI
make check-web    # the web app's lint, types, tests and build
make eval         # the quality gate before a change is kept (~10 min, ~$0.2)
make help         # every command
```

The [guide](docs/guide.md) covers the app, running and changing it. The [technical report](docs/technical-report.md) covers how it works and why. [Demo](docs/demo.md) is a nine-minute walk through the app with questions that were tried. [Evaluation](docs/evaluation.md) and [experiments](docs/experiments.md) cover how each choice was measured.

## License

[MIT](LICENSE). The reports in the corpus remain the property of their publishers and are not covered by this license.
