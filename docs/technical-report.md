# ESG Intelligence Assistant: Technical Report

*27 December 2026, for `v1.1.0`. Author: Bünyamin Polat · Course: CAS Language AI 2, ZHAW.*

## Abstract

Corporate sustainability reports run to a hundred pages or more, mix narrative with tables and
charts, follow different fiscal calendars and name the same metric in different ways. The ESG
Intelligence Assistant turns such reports into a verifiable knowledge base. It reads each report
with Docling, extracts seven core KPIs (five environmental, two social), the entities it names and a
summary on one template, and answers questions in plain language. Every value and every answer points
back to its page and table cell.

The central design choice is a division of labour: the language model names, phrases and cites,
and code reads, converts, computes and checks every number. Each method, model and prompt was
chosen by an experiment against measured alternatives (E1–E41). The scoring used hand-checked gold
sets, held-out test sets scored once, and reference sets that a jury of three model families
confirmed.

The app's library holds 15 reports of three chip companies: NVIDIA, AMD and Micron, FY2021–2025. It was
tested on these and on reports of five more companies:
- KPI extraction reached F1 0.95 with no wrong value on test tables it had never seen, and read every
  gold value right after general rules for the errors those tables showed.
- On companies it had never seen, read blind, it first got only 5 of 54 KPI values complete (E39): rules
  said where to look for a row's name and unit. With the model locating them and code checking its
  quotes, four other companies gave 23 of 39, 23 of 26 in ordinary tables and none in charts (E40).
- 17 of 17 KPI questions across five companies are answered correctly, against 0.95 for plain
  retrieval-augmented generation with the same search (0.57 before the search was improved). The
  questions were drafted from the KPI store the system reads.
- All 37 answers of the app's own setup were fully supported by their sources, claim by claim,
  according to a jury of three model families.

The app runs locally as a React and FastAPI product. A user picks companies from a catalogue or
uploads a PDF, and the same pipeline builds it.

## 1. Introduction

### 1.1 Problem

Answering "how did Scope 1 emissions change over five years?" for several companies means reading
several long reports. The reader has to find the right table in each, understand which row is
which metric, and reconcile units, fiscal calendars and values that later reports restate.
General-purpose chat assistants answer such questions fluently but do not show where a number comes
from, and they produce numbers that the report does not contain.

### 1.2 Goals and scope

The project was proposed to the supervisor with five elements:
- document parsing with Docling;
- entity extraction (GLiNER as a candidate);
- PDF upload;
- retrieval-augmented question answering;
- comparison across companies and years.

Its goals were:

1. **Source-grounded answers:** every value, entity, summary bullet and answer carries its report
   and page, and its table cell where there is one.
2. **Numbers from structure, not from the model:** values come from table cells and a SQLite store,
   and code computes changes, rankings and sums.
3. **Decisions by measurement:** every choice is an experiment with a baseline, a gold set and a
   metric, logged to MLflow.
4. **A usable product:** someone who clones the repository can run the app and build the reports
   they need.

Non-goals: scanned reports (no OCR), reports that write numbers in non-US formats, and a hosted
deployment (decision D140: the app runs locally and in a Docker image).

## 2. Data

### 2.1 Corpus

The app's library covers three chip companies, each with one yearly report that covers environment,
social and governance in one document with its own data tables:

| Company | Role | Fiscal years |
| --- | --- | --- |
| NVIDIA | compute chips | FY2021–FY2025 (ends late January) |
| AMD | compute chips | calendar 2021–2024, FY2025 (ends late December) |
| Micron | memory | calendar 2021–2023, FY2024–FY2025 (ends late August) |

NVIDIA and AMD design chips and have them made, while Micron runs its own factories. Its emissions and
energy use are therefore far higher: a comparison shows this difference in business as much as anyone's
progress.

**Reports for testing only.** Ten more reports, of Amazon (cloud) and Equinix (data centres) for
2021–2025, are built by the same pipeline and read by the evaluation sets, but the app does not list
them. They were part of the library until the last version. Keeping them as test data shows how the
system does on companies outside its library, and keeps every measured result valid.

`data/manifest.csv` is the hand-curated catalogue, with one row per report from the company's
official site. The `register` stage computes facts from each PDF: hash, page count, dates, cover
text and a text fingerprint. `validate` cross-checks both.

The reports stay the property of their publishers. The pipeline downloads them from their official
URLs, and the repository does not redistribute them. A site that refuses automated download gets
its PDF by hand; the project does not work around a refusal.

Three further test reports served as uploads the code had never seen: Alphabet's FY2025 Environmental
Report, Intel's 2021 report and Nestlé's 2023 report.

### 2.2 Pitfalls in the data

Five properties of the reports shaped the data model:
- **The title year is not the fiscal year.** AMD's "2024-25" report covers 2024; Micron's "2026"
  report covers FY2025. Each report stores the fiscal year it covers, its period start and end,
  and its publication year separately.
- **Fiscal years differ between companies.** NVIDIA's FY2025 runs from February 2024 to January
  2025, while Amazon and Equinix use the calendar year. The Reports page and each report's page
  show the exact period, and the model is told it with every question. The Compare chart puts
  values under one plain year and says that the month a year ends in differs, so two values of
  "2025" can cover periods up to eleven months apart.
- **One report holds several years,** and later reports restate earlier values. In the 25 reports,
  24 of 176 KPI values per company and year were restated. Every observation keeps its source report, and the
  comparison takes each year from the newest report that gives it.
- **Scope 2 comes market-based and location-based,** and some tables do not say which. A Scope 2
  value whose row, group rows and title name no method is flagged.
- **The data is self-reported.** The app presents values "as reported in" a report, not as verified
  facts.

## 3. Architecture

![Architecture](architecture.png)

The system has two layers.

- **Build, offline.** `make pipeline` turns reports into rebuildable artifacts:
  1. `download`, `register` and `validate` the catalogue;
  2. `parse` with Docling and `clean`;
  3. four stages that read only the clean report and therefore run at the same time, each in its
     own process: `kpi`, `entities`, `summarize` and `index`;
  4. `build_db`, which writes the SQLite database.

  The stages and what each needs are listed once, in `configs/pipeline.yaml`. Running the four
  stages at once took an upload from about 11 to 6.4 minutes.
- **Serve, at request time.** A FastAPI backend wraps the functions the pipeline and the query
  flow already have; it computes nothing of its own. The React app (Vite, TypeScript) shows the
  results. Questions run through one LangGraph flow (Section 4.4).

There is one code path. An upload, or a catalogue report added from the app, runs the same stage
modules for one document through a queue that builds one report at a time. The memory Docling
needs on long reports is the reason for that limit.

**Storage.** Each stage writes its own JSONL or JSON outputs under `data/processed/`, and only
`build_db` writes `data/db/esg.db`. After the last build the database holds 28 documents, 651
metric observations, 9,137 entities, 28 summaries and 547 targets. The search index is an embedded
ChromaDB store with BM25 beside it.

**Incremental builds without DVC.** Each stage skips a report whose stored output records the same
inputs: the clean report, the stage's settings and prompts, and a fingerprint of the code that
decides its output. A code change that leaves outputs as they are can be accepted with
`make restamp` instead of rebuilding. DVC was tried first and removed (D30), and so was Airflow
(D133): its scheduling, sensors and backfills were never used, and `make pipeline` runs the same
stages from the same configuration.

## 4. Methods

### 4.1 Parsing

Docling turns each PDF into headings, paragraphs, tables cell by cell, chart text and text set on
photos. Each element keeps its page and bounding box.

`clean` keeps the elements worth reading and drops page headers and footers, navigation bands,
decorative images and tables of contents. A table that Docling broke is rebuilt from the PDF's own
words.

OCR was left out on purpose: all 25 reports have a text layer, and OCR would only add digit errors.
Docling's peak memory on a long report is 9–13 GB, set by its heaviest pages. Neither its queue
settings nor reading page ranges lowered it (T174).

### 4.2 KPI extraction

Seven core KPIs are read from report tables:
- Scope 1, Scope 2 market-based and Scope 3 emissions;
- energy consumption and the renewable electricity share;
- the recordable injury rate and women in the workforce (social).

Location-based Scope 2 and the Scope 1 + 2 total are read beside them as checks and never shown.
Water, waste and women on the board were KPIs until the last version. Too few companies give them
year after year for a comparison, so they were left out (E36), and a question about them is answered
from the report's text.

Each table goes through three steps:

1. **The LLM reads the layout.** For each table, with the text above it, it says which row reports
   which metric and quotes the row's name, its unit and whether the values cover the whole company,
   wherever the page writes them. It never writes a number (E40).
2. **Code checks the quotes and reads the values.** The name must stand in that row and the unit on
   the page; every number and year comes from the cell. Units are converted
   through `configs/kpi_schema.yaml` and read by general rules, not by a list of each company's
   spellings.
3. **Code checks the values.** Totals must add up, shares must stay within 0–100%, and large jumps
   from year to year are flagged. A flagged value is kept and shown with its warning; only a
   share read with no unit and outside 0–100, an amount from a neighbouring row, is left out.

The method was chosen by experiment (E1–E4) on two development sets (NVIDIA FY2025, Alphabet's GHG
table) and a held-out test set (Amazon's carbon footprint table), scored once after the method was
frozen:

| Method | F1, development | F1, held-out test | Wrong values on test |
| --- | --- | --- | --- |
| Rules (row labels matched to the schema) | 0.63 | 0.67 | 0 |
| LLM writes the values | 0.79 | 0.31 | 9 |
| **LLM names the metric, code reads the value** | **1.00** | **0.84** | **0** |

With the method fixed, the model was chosen the same way (E3). Qwen3.8 27B kept the development
score and reached 0.89 on the test set, where smaller and mixture-of-experts models skipped whole
tables.

**Generalization (E24).** Test sets for AMD FY2025, Micron FY2025 and Equinix FY2023 were built
without anyone reading the pipeline's output. Three model families read an image of each page and
listed its values, and a value entered the set when two of three agreed.
- The frozen extractor first scored F1 0.918 with no wrong value.
- The misses were two general errors, fixed by three general rules:
  - a year column with a note ("2019 (Baseline)");
  - a renewable share of electricity or of all energy, depending on what the table measures;
  - a Scope 1 + 2 total whose label does not say so but whose values are the sum.
- After the rules, F1 was 0.981, every gold value was found, and no value was wrong. The sets that
  showed the errors are no longer held out, and later blind tests on new companies scored far
  lower (E39, E40), so 0.918 is no estimate for an unseen report.
- On the seven KPIs alone the blind score is F1 0.946 (61 of 68 values, none wrong), and every gold
  value is read right now (E36).

**Social metrics (E33).** The injury rate and women in the workforce were added last, with women on the
board, which E36 dropped again. On 51 values of the three that the jury listed, the mapper scored F1
0.84 blind with no wrong value, and 0.98 after general rules for what it missed.

**Values in other forms (E37).** Not every value stands in a table with its own year header. Rows the
parser left above a table piece are read with it, and a table that goes on over the page takes the
years of the page before. Where a table gives employees by gender in numbers only, code computes the
share of women and marks it as computed. With these rules AMD has all seven KPIs for 2021–2025.

**Bar charts (E38).** Micron prints its injury rate over the years only in a bar chart. Code reads such a chart when
it prints its values: the years stand on an axis, and the colour of a bar says which series of the
legend its number belongs to. The result is a table like any other, with the box of each number, and
the model only names its rows. A chart that is not sure gives nothing. The library now holds 100 of
its 105 values (three companies, seven KPIs, 2021–2025); the other five are Micron's Scope 3, which
its reports leave to its CDP questionnaire.

Reports from outside the corpus were uploaded to make the reading rules general, and each problem
was fixed by a rule rather than a company-specific entry. Examples:
- a footnote mark set small after its number ("3.31¹", Nestlé), told apart by the size and height
  of its ink;
- a scale word that must never be lost ("billions of gallons", Intel);
- a section read with another section's year columns (Alphabet's water rows, a KPI then).

**Fail closed.** A report that writes decimals with a comma gets no KPIs, and its page in the app
says why. Read the US way, "12.952" would be a thousand times too small.

### 4.3 Retrieval

**Chunks.** Each report is split by section into chunks of up to about 380 words. Every table row
becomes a chunk of its own, written as a sentence with its group and years: "GHG Emissions
(MT CO2e) › Scope 1: FY25 12,952; FY24 11,896".

**Search.** Voyage 4 large embeddings (through OpenRouter, stored in ChromaDB) and BM25 are fused by
reciprocal rank fusion, with BM25 at a tenth of the weight (E13b). At equal weight, word matches
pulled the wrong chunks up for questions asked in a user's own words. Voyage's rerank-3 then reorders
the first 30 candidates (E28). Over several reports it also reads whose passage it is, and the best
passage of each company goes in front, so none is pushed out of what the model reads (E41).

| Experiment | Choice | Evidence |
| --- | --- | --- |
| E5–E6b | Section chunks, table rows as sentences, hybrid search | Pilot recall@5 0.941; the answer's evidence within its 1,500-word budget for every question |
| E13b | BM25 at weight 0.1 | Reworded questions: evidence within the budget 0.79 → 1.00 |
| E25 | For several reports, search per company and year | Evidence within the budget +0.31 on the five companies' latest reports |
| E28 | Voyage rerank-3 | 68 jury-checked questions over all 25 reports: MRR 0.805 → 0.931, reworded 0.648 → 0.846, no question lost; +0.5 s and $0.0003 a question |
| E29 | Keep 380-word sections | With the reranker, 200-, 380- and 600-word sections and small-to-big stay within one question of each other |
| E30 | Keep ChromaDB | On the 11,434 vectors, ChromaDB, LanceDB and Qdrant match an exact search in 15–20 ms |
| E41 | Each company's best passage in front after reranking | 14 questions across reports: evidence within the budget 0.726 → 0.815; without a named company or year 6 → 0 |

### 4.4 Question answering

Every question runs through one LangGraph flow (`esg.qa.flow`):

- **understand:** the question is written out in full. A follow-up such as "and its target?"
  becomes a standalone question, and an off-topic question is answered without looking anything
  up (E22–E23: 32 of 34 cases right).
- **cached:** a question asked before over the same reports, with the same models, prompts, code
  and data, returns its kept answer: 10.3 s became 0.9 s.
- **The query graph** (`esg.qa.graph`), run as a subgraph, over one report or several.
  - A router names the metrics, companies and years while a search finds passages.
  - Facts come from SQLite with page and cell, and code computes changes, conversions to a common
    unit, rankings and sums.
  - For a question about targets, the targets each company's newest report lists on the topic are
    facts too, with level, deadline, status and pages (E34: 0.83 → 0.94 on 13 questions).
  - The model phrases the answer from the facts and passages.
  - A verify step checks every number against the sources; on a miss, the model answers once more.
    It also puts values the answer compares in one unit when the reports write them in several, as
    "62,033 thousand m³" and "409,814 m³" (E36).
  - When one report's database values do not answer a question, the passages alone do.
- **remember:** a LangGraph checkpointer keeps the conversation by its id.

The app streams each step to the page as it ends.

**Why a graph across reports (E17, E36).** One search does not always bring the right table row of
every report. On 17 questions across the five companies' latest reports, whose values were each
confirmed on their table by the jury (mean of three runs with today's search):

| | Correct | Evidence cited | Numbers found in the sources | Seconds per question |
| --- | --- | --- | --- | --- |
| Retrieval chain over the five reports | 0.95 | 0.82 | 0.89 | 2.3 |
| **Query graph** | **1.00** | **1.00** | **0.99** | **3.2** |

When the graph was chosen, the chain scored 0.57. A search per company (E25) and the reranker (E28)
came later and closed most of that gap. The graph still adds the last question in 17, the source of
every value, and changes and sums computed by code. The questions were drafted from the KPI store
the graph reads, so they ask only for values the pipeline had already read, which favours it.

**One report too (E35).** On one report the chain was as accurate and faster, so it first kept those
questions. But it worked out changes itself, and 18% of its answers carried a warning for a number no
source writes. With values from the database and passages as the fallback, 50 questions on the pilot
are answered as well (0.998 as written, 0.990 reworded, against 1.000 and 0.991), 2% are marked, and
an answer takes about 1.5 s longer. With seven KPIs instead of thirteen, 4 of the 44 answers as written
are marked: the model again works out the changes of water, waste and location-based Scope 2, and all
four are right (E36).

**Architecture over model scale (E19).**
- With the retrieval chain and the search of that time, the five-company set scored 0.555 both with
  Qwen3.8 27B and with a much larger GPT model.
- With the query graph both models scored 1.000, but Qwen cited the right sources far more often
  (citation recall 0.933 against GPT's 0.333) and cost 2.7 times less.
- What lifted the score was what reached the model, not the model tier: later a better search lifted the
  chain to 0.95 with the same Qwen model (E36).

**Workflow over agent (E26).** A bounded three-step agent was measured against the fixed graph.
- It answered more multi-hop questions (0.958 against 0.854).
- It cost more and took about twice as long.
- The app's questions did not need it, so it was removed (D128). An agent is added only where the
  next step depends on intermediate results.

### 4.5 Named entities

The `entities` stage lists, in eight labels, the organizations, standards and certifications,
people, roles, places, products, materials and technologies a report names, each with its pages.
The LLM reads a page at a time with the annotation rules in its prompt. A name is kept only where
it occurs in the text as written, and code cuts it to its shortest complete form.

Measured on 269 hand-annotated mentions on 12 pages of the five FY2025 reports of the corpus at the
time (Apple and Microsoft have since left it). On the 235 mentions of the three reports that remain,
the extractor scores F1 0.87 (three runs) and the dictionary 0.50. Prompt and labels were tuned on
these pages; there is no held-out set.

| Extractor | F1 |
| --- | --- |
| Dictionary and patterns (baseline) | 0.50 |
| GLiNER 2.5, GLiNER-Relex, NuExtract3 (zero-shot) | 0.25–0.32 |
| Qwen3.8 27B, a page at a time, eight labels (E8–E10) | **0.86** |

The zero-shot models found names but could not tell those the report says something about from the
rest. Asking the report fixed questions (E9) missed a third of the key entities.

### 4.6 Summaries

Every report is summarized on one template (`configs/summary.yaml`):
- the KPIs of its year, which come from the database;
- per topic (climate, energy, water, circularity, nature, supply chain, people, governance), the
  current state and the targets in bullets with their pages;
- a targets table with goal, level, base year, deadline, status, progress and pages.

The model reads the report in batches of pages and takes notes; one call per topic then writes the
bullets (map-reduce, E11). Code drops a bullet that cites no page the model read, and checks every
number against the pages it cites.

In E11 a jury of three model families judged the bullets: 0.92 were supported by their pages and
99% of the numbers were found. Reading the whole report in one call left 1 run in 3 without a
summary.

E31 then pinned one provider, switched thinking off and ran four calls at once. The scores held,
and a 122-page report was summarized 2.2 times faster.

A failure mode found later (T186): some calls looped on whitespace inside their JSON until their
token bound, and the notes of their page batch were lost (14 of 586 calls in one rebuild). The
loop repeats at temperature 0 and ends when the same call is asked again at 0.3; such calls are
now asked again warmer.

### 4.7 Guards

- **Number check of every answer** (`esg.qa.verify`, T184). Code checks each number of an answer
  against what the model read: the report's title and period, the passages and facts, and the
  question.
  - A fiscal-year label counts as its year, and the digits of a name ("CO2e") are not numbers.
  - On 244 real answers, no answer was flagged for a number its sources write.
  - The 15 flagged answers held numbers the model calculated itself (changes in percent,
    differences), all correct but not in the report. They are shown with a warning.
- **Prompt injection (E32).** Report text and questions are treated as data, not instructions.
  Without the guard, one of eight attacks got through (the summary followed a page); with it,
  eight of eight held in three runs.
- **Fail closed.** Unsupported number formats get no KPIs. A scanned PDF is stopped before it is
  built. A catalogued report whose PDF is missing raises an error instead of quietly skipping a
  step. An upload already in the library is recognized by its hash or text fingerprint.

## 5. Evaluation method

**Experiment protocol (D43).** Each experiment has a question, alternatives including a simple
baseline, one gold set for every candidate, and a metric fixed before the runs. Development sets
are used for tuning. A held-out test set is scored once, after the configuration is frozen. All
runs are logged to MLflow, and `docs/experiments.md` ties each experiment to its decisions and runs.

**Reference sets.** The pilot's KPI and question sets were checked by hand against the PDF. Later
sets were made without anyone reading the pipeline's output: a model drafted the items, and three
model families (GPT, Gemini, Claude) checked each one on its page or evidence. An item was kept
when two of three agreed. None of the three is of the app's own model family (Qwen). This covers:
- the KPI test tables;
- the 68 retrieval questions over all 25 reports;
- the cross-company questions;
- the summary targets;
- a silver set of entities.

**Metrics.**
- **Retrieval:** recall@k, MRR, and context precision and recall as RAGAS defines them, with the
  gold evidence rather than a model deciding relevance.
- **Answers:** correctness against key facts and values, false abstention, citation precision and
  recall, and numeric faithfulness.
- **KPIs:** precision, recall and F1 on values, plus wrong and ungrounded values.

**Judging answers (E19).** Each juror split an answer into atomic claims and judged each against
the context the answering model was given. It also judged the answer's faithfulness and relevancy
as a whole. A verdict held when two of three agreed. Where a juror belonged to the answering
model's family, scores were also reported without it.

**Quality gate.** `make eval` (about 10 minutes, $0.2) scores KPIs, search, answers, the query graph,
a summary, entities, question understanding and prompt injection, and fails below the limits in
`configs/eval_thresholds.yaml`. It runs before a model, prompt or setting change is kept.

## 6. Results

The gate before `v1.0.0` (T192), with the KPI rows as measured on 27 December 2026 (E36):

| Component | Result | Set |
| --- | --- | --- |
| KPI extraction | precision 1.000, recall 1.000, no ungrounded value | 138 values of all gold tables (pilot, Alphabet, Amazon, AMD, Micron, Equinix) and 37 social ones in 7 reports |
| Retrieval, pilot | evidence within the budget 1.000, as written and reworded | 20 hand-checked questions |
| Retrieval, 25 reports | evidence within the budget 1.000 in its own report, 0.956 across all | 68 jury-checked questions |
| Answers, one report | correct 1.000, as written and reworded | pilot gold questions |
| Answers, five companies | 17 of 17 correct | jury-confirmed questions |
| Summary | every number found on its pages; targets F1 0.800 | pilot report |
| Entities | overlap F1 0.875 | pilot pages |
| Question understanding, prompt injection | 13 of 13, 8 of 8 | fixed cases |

Answer faithfulness by the jury (E19): 37 of 37 answers of the query graph with Qwen3.8 27B fully
supported, on one report and across five. Over all 11 runs, which also cover the setups
it was compared with and ask the same 37 questions again, 185 of 199. Summaries: 92% of bullets supported, 99% of numbers found (E11).

**Cost and time** (Qwen3.8 27B through OpenRouter):

| Task | Cost | Time |
| --- | --- | --- |
| Building a report | $0.002–0.006 a page; about $0.30 for a typical 84-page report | 1.5–7 s a page; 2 to 5 minutes for most reports |
| Building all 25 reports | about $7 | about 2.5 hours |
| A question | about $0.001–0.003 | 1–8 s |
| Asking the jury about an answer | $0.03–0.04 | 3–5 s |

## 7. Engineering

- **Reproducible environment:** uv for Python 3.12, npm for the web app, and `make` as the entry
  point for every command.
- **Tests:** more than 600 Python tests and 60 of the web app. They stay off the network and off the machine's own
  index and caches (T165, #110). GitHub Actions runs them on every push, together with the web
  app's lint, types, tests and build, and a Docker image build.
- **Versioned behaviour:** prompts are files (`prompts/<role>_v<N>.md`), and models and parameters
  live in `configs/`.
  - One `llm` line names the model of every LLM step: OpenRouter by default, Ollama offline, or an
    OpenAI-compatible server of one's own.
  - A change to a prompt or setting marks the affected outputs out of date, and the answer cache
    keys on them too.
- **Observability:** `ESG_TRACING=1` traces every question's steps in MLflow (understanding,
  search, reranker, model calls and the graph's nodes).
- **Reproducibility of model output.** Temperature 0 and a seed did not make answers repeatable
  across providers (E21). Pinning one provider and switching thinking off made the KPI mapper
  stable on every table of its stability set. A repeat run in December showed that an ambiguous
  row outside the gold sets can still flip between runs, while the gold values stayed right. On
  Alphabet's renewable table the wrong reading was an amount in MWh stored as the share, so a
  check now leaves out a share read with no unit and outside 0–100.

## 8. Discussion: what was learned

1. **Let the model name; let code count.** Asked to write values, the model brought 13 of 91 values
   of Alphabet's GHG table. Asked to name the row, it brought 91 of 91. The model's job is meaning,
   code's job is the number.
2. **A single gold set misleads.** Rules scored F1 0.900 on the pilot and 0.353 on another
   company's table, where they silently misread seven values. Held-out and unseen reports were
   essential.
3. **What reaches the model matters more than its size.** A stronger model did not fix cross-report
   questions (E19). A query graph with facts from SQL did, and a better search brought plain
   retrieval from 0.57 to 0.95 (E36). A baseline has to be measured again when the parts it shares
   with the system improve.
4. **Use an agent only where the next step depends on intermediate results** (E26).
5. **Flag rather than delete, unless it cannot be right.** The plausibility checks flagged every
   wrong value in the test set, and the flags on correct values marked real events. Only a value
   that cannot be what it claims, such as an amount in MWh stored as a share, is left out.
6. **Temperature 0 is not determinism.** Providers, thinking and constrained decoding all varied
   the output. One provider looped on whitespace until its token bound.
7. **Judges need judging.** The three-family jury avoided one family grading itself. Its agreement
   with human labels was not measured beyond the hand-checked pilot sets.

## 9. Limitations and future work

- **Language and format.** The KPI tables are read as English reports in US number format write
  them. The answer number check is also tuned to English writing (fiscal-year labels). Other
  formats fail closed, with no value rather than a wrong one, but they are not supported.
- **New companies.** KPI values in tables that name their years are mostly read, 23 of 26 in a blind
  test. Those that stand only in a chart with lines or backgrounds, or in a table without years, are
  not (0 of 13); they stay empty (E40).
- **"Not in the reports".** Over many reports the model reads 1,500 words, so an answer can still say
  that something is not reported when it is: 3 of 20 test answers did, against 8 before E41.
- **Calculated numbers.** For a value outside the seven KPIs, such as water use, an answer
  over one report may calculate a change itself; the check cannot tell a correct calculation from an
  invented number and shows it with a warning. A proposed fix
  was set aside (D139): the model would declare where each number comes from, or how it was
  computed, and code would verify that exactly.
- **Memory.** Docling needs 9–13 GB on long reports, so a machine with 8 GB cannot build them.
- **Scanned reports and charts.** There is no OCR. Bar charts are read when they print their
  values; pie charts and charts that only draw them are not.
- **Evaluation of the judges.** A calibration of the jury, or of a single LLM judge such as RAGAS's
  faithfulness, against human labels would show how far their verdicts can be trusted.
- **Monitoring.** Beyond optional tracing, answers in use are not scored continuously. Sampling answers to the jury would be a light way to do it.
- **Deployment.** The app runs locally and in a Docker image. A hosted, read-only demo was costed
  (Cloud Run within its free tier) and left out (D140).

## Appendix: running it

```bash
make setup     # Python environment (Docling included)
make app       # the app on http://localhost:8000; build reports from the Reports page
make pipeline  # build the 15 reports of the library and the 10 of the tests (~2.5 h, ~$7)
make eval      # the quality gate (~10 min, ~$0.2)
make check     # lint and tests
```

Further reading in the repository:
- [`guide.md`](guide.md): using, running and changing the app.
- [`evaluation.md`](evaluation.md): every experiment with its tables.
- [`experiments.md`](experiments.md): experiments, decisions and runs.
- [`demo.md`](demo.md): a nine-minute walk through the app.
