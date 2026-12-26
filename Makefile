.DEFAULT_GOAL := help
.PHONY: help setup lint format test check check-web pipeline restamp validate-data eval-kpi eval-retrieval eval-qa eval eval-full experiments judged diagrams app api web docker-build docker-run mlflow

help:  ## List available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-14s %s\n", $$1, $$2}'

# --- Code -------------------------------------------------------------------
setup:  ## Create the project's Python 3.12 environment
	uv sync

lint:  ## Ruff lint + format check
	uv run ruff check .
	uv run ruff format --check .

format:  ## Auto-fix lint issues and format code
	uv run ruff check --fix .
	uv run ruff format .

test:  ## Run unit tests
	uv run pytest

check: lint test  ## Everything CI runs

# --- Pipeline ---------------------------------------------------------------
pipeline:  ## Run the stages in configs/pipeline.yaml (at once where they can)
	uv run python -m esg.pipeline

restamp:  ## Accept a code change that leaves a stage's outputs as they are: make restamp STAGE=entities
	uv run python -m esg.restamp $(STAGE)

validate-data:  ## Check manifest, PDFs and registry (errors fail, warnings are listed)
	uv run python -m esg.ingestion.validate

eval-kpi:  ## Score the chosen KPI method on the dev gold sets, logged to MLflow
	uv run python -m esg.eval.kpi --method llm_mapper

eval-retrieval:  ## Score every chunking and retriever on the QA gold sets, logged to MLflow
	uv run python -m esg.eval.retrieval

eval-qa:  ## Answer the QA gold questions and score the answers (needs the index), logged to MLflow
	uv run python -m esg.eval.answers --system graph

eval:  ## Quality gate: KPIs, search, answers, graph, summary, entities and questions; fails below configs/eval_thresholds.yaml (~10 min, ~$0.2)
	uv run python -m esg.eval.kpi --method llm_mapper --split all --check
	uv run python -m esg.eval.kpi --method llm_mapper --split all --set social --check
	uv run python -m esg.eval.retrieval --chunking section --tables rows --retriever hybrid --wording question --origin hand --check
	uv run python -m esg.eval.retrieval --chunking section --tables rows --retriever hybrid --wording paraphrase --origin hand --check
	uv run python -m esg.eval.search --set reports25 --rerank app --check
	uv run python -m esg.eval.search --set reports25 --rerank app --across --check
	uv run python -m esg.eval.answers --system graph --wording question paraphrase --origin hand --check
	uv run python -m esg.eval.corpus --set esg5 --system graph --wording question --check
	uv run python -m esg.eval.corpus --set targets5 --system graph --wording question --check
	uv run python -m esg.eval.summary score --docs nvidia_fy2025_sr --method map_reduce --no-judge --check
	uv run python -m esg.eval.ner --extractor llm --docs nvidia_fy2025_sr --check
	uv run python -m esg.eval.understand --code-only --check
	uv run python -m esg.eval.injection --check

experiments:  ## Write docs/experiments.md: every experiment with its decisions and MLflow runs
	uv run python -m esg.eval.registry

judged:  ## Write eval/judged/: the answers and summary bullets the jury judged, from MLflow
	uv run python -m esg.eval.judged

# Mermaid CLI and the Iconify packs whose logos the diagrams show, pinned; the packs are registered
# under Font Awesome prefixes, the ones a Mermaid label reads (see docs/architecture.mmd)
MMDC := npx -y @mermaid-js/mermaid-cli@12.2.0
ICON_PACKS := --iconPacksNamesAndUrls \
	"fab\#https://cdn.jsdelivr.net/npm/@iconify-json/logos@1.2.21/icons.json" \
	"fas\#https://cdn.jsdelivr.net/npm/@iconify-json/simple-icons@1.2.107/icons.json" \
	"far\#https://cdn.jsdelivr.net/npm/@iconify-json/mdi@1.2.3/icons.json" \
	"fak\#file://$(CURDIR)/docs/assets/docling-icons.json"

diagrams:  ## Render docs/architecture.png and docs/langgraph_query_flow.png from their .mmd files
	for d in architecture langgraph_query_flow; do \
		$(MMDC) -i docs/$$d.mmd -o docs/$$d.png -b white -s 3 -C docs/diagram.css $(ICON_PACKS) || exit 1; \
	done

eval-full: eval  ## The gate, then the cases a jury judges: questions as they are understood (E23, ~$0.15 more)
	uv run python -m esg.eval.understand --check

# --- App --------------------------------------------------------------------
app:  ## Start the app on http://localhost:8000: builds the web app, then the API serves it
	@test -d web/node_modules || npm ci --prefix web
	npm --prefix web run build
	ESG_WEB_DIST=web/dist uv run uvicorn esg.api.app:app --port 8000

api:  ## Start the web UI's backend (FastAPI) on http://localhost:8000 (docs at /api/docs)
	uv run uvicorn esg.api.app:app --reload --port 8000

web:  ## Start the web app on http://localhost:5173 (needs `make api`; first time: npm ci --prefix web)
	npm --prefix web run dev

check-web:  ## Lint, type-check, test and build the web app (what CI runs for web/)
	npm --prefix web run check

docker-build:  ## Build the app image: the API serving the built web app (Docker must be running)
	docker build -t esg-assistant .

docker-run:  ## Run the image on http://localhost:8000 (this computer only) with ./data and .env
	docker run --rm -p 127.0.0.1:8000:8000 --env-file .env -v "$(CURDIR)/data:/app/data" -v esg-models:/models esg-assistant

# --- Quality ----------------------------------------------------------------
mlflow:  ## MLflow UI on http://localhost:5001 (5000 is taken by macOS AirPlay)
	uv run mlflow ui --backend-store-uri sqlite:///mlflow.db --port 5001
