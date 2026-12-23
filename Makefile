.DEFAULT_GOAL := help
.PHONY: help setup lint format test check check-web pipeline restamp validate-data eval-kpi eval-retrieval eval-qa eval eval-full experiments app api web docker-build docker-run airflow airflow-stop mlflow

help:  ## List available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-14s %s\n", $$1, $$2}'

# --- Code -------------------------------------------------------------------
setup:  ## Create the project's Python 3.12 environment (Airflow's comes with `make airflow`)
	uv sync

.PHONY: setup-airflow
setup-airflow:  ## Create the isolated Airflow environment (make airflow does it the first time)
	uv venv --python 3.12 --allow-existing $(AIRFLOW_VENV)
	uv pip install --python $(AIRFLOW_VENV) "apache-airflow==$(AIRFLOW_VERSION)" \
		--constraint $(AIRFLOW_CONSTRAINTS)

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
pipeline:  ## Run the stages in configs/pipeline.yaml (at once where they can), without Airflow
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
	uv run python -m esg.eval.answers

eval:  ## Quality gate: KPIs, search, answers, graph, summary, entities and questions; fails below configs/eval_thresholds.yaml (~10 min, ~$0.2)
	uv run python -m esg.eval.kpi --method llm_mapper --split all --check
	uv run python -m esg.eval.retrieval --chunking section --tables rows --retriever hybrid --wording question --origin hand --check
	uv run python -m esg.eval.retrieval --chunking section --tables rows --retriever hybrid --wording paraphrase --origin hand --check
	uv run python -m esg.eval.search --set reports25 --rerank app --check
	uv run python -m esg.eval.search --set reports25 --rerank app --across --check
	uv run python -m esg.eval.answers --context retrieved --wording question paraphrase --origin hand --check
	uv run python -m esg.eval.corpus --set esg5 --system graph --wording question --check
	uv run python -m esg.eval.summary score --docs nvidia_fy2025_sr --method map_reduce --no-judge --check
	uv run python -m esg.eval.ner --extractor llm --docs nvidia_fy2025_sr --check
	uv run python -m esg.eval.understand --code-only --check
	uv run python -m esg.eval.injection --check

experiments:  ## Write docs/experiments.md: every experiment with its decisions and MLflow runs
	uv run python -m esg.eval.registry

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

docker-run:  ## Run the image on http://localhost:8000 with ./data and .env; models cached in a volume
	docker run --rm -p 8000:8000 --env-file .env -v "$(CURDIR)/data:/app/data" -v esg-models:/models esg-assistant

# --- Orchestration ----------------------------------------------------------
# Airflow lives in its own venv under .airflow/, installed with the official constraints
# file, so its pinned packages never mix with the project environment. Its tasks call
# `uv run` in the project environment. The venv's bin/ goes on PATH because `standalone`
# starts its components as `airflow ...` subprocesses.
AIRFLOW_VERSION := 3.4.0
AIRFLOW_HOME := $(CURDIR)/.airflow
AIRFLOW_VENV := $(AIRFLOW_HOME)/venv
AIRFLOW_LOG := $(AIRFLOW_HOME)/standalone.log
# pgrep pattern for this project's standalone process; [a] keeps it from matching the recipe's
# own shell, whose command line contains the pattern text.
AIRFLOW_STANDALONE := $(AIRFLOW_VENV)/bin/[a]irflow standalone
AIRFLOW_CONSTRAINTS := https://raw.githubusercontent.com/apache/airflow/constraints-$(AIRFLOW_VERSION)/constraints-3.12.txt
AIRFLOW_ENV := PATH="$(AIRFLOW_VENV)/bin:$$PATH" \
	AIRFLOW_HOME="$(AIRFLOW_HOME)" \
	AIRFLOW__API__HOST=127.0.0.1 \
	AIRFLOW__CORE__DAGS_FOLDER="$(CURDIR)/orchestration/airflow/dags" \
	AIRFLOW__CORE__DAGS_ARE_PAUSED_AT_CREATION=False \
	AIRFLOW__CORE__LOAD_EXAMPLES=False \
	AIRFLOW__USAGE_DATA_COLLECTION__ENABLED=False \
	SCARF_ANALYTICS=false

$(AIRFLOW_VENV)/bin/airflow:  # the Airflow environment, made once
	$(MAKE) setup-airflow

airflow: $(AIRFLOW_VENV)/bin/airflow  ## Start Airflow in the background (if needed) and trigger esg_pipeline on http://localhost:8080
	@export $(AIRFLOW_ENV); \
	mkdir -p "$(AIRFLOW_HOME)"; \
	printf '{"admin": "admin"}\n' > "$(AIRFLOW_HOME)/simple_auth_manager_passwords.json.generated"; \
	if curl -fsS -m 5 http://127.0.0.1:8080/api/v2/monitor/health >/dev/null 2>&1; then \
		echo "Airflow is already running."; \
	elif pgrep -f "$(AIRFLOW_STANDALONE)" >/dev/null; then \
		echo "Airflow is running but not healthy; run make airflow-stop first." >&2; exit 1; \
	elif nc -z 127.0.0.1 8080 >/dev/null 2>&1; then \
		echo "Port 8080 is in use by another program, not Airflow." >&2; exit 1; \
	else \
		nohup "$(AIRFLOW_VENV)/bin/airflow" standalone > "$(AIRFLOW_LOG)" 2>&1 < /dev/null & \
		pid=$$!; \
		echo "Starting Airflow in the background (PID $$pid)..."; \
		for _ in $$(seq 1 120); do \
			if grep -q "Airflow is ready" "$(AIRFLOW_LOG)"; then break; fi; \
			if ! kill -0 $$pid 2>/dev/null; then tail -50 "$(AIRFLOW_LOG)" >&2; exit 1; fi; \
			sleep 1; \
		done; \
		if ! grep -q "Airflow is ready" "$(AIRFLOW_LOG)"; then \
			echo "Airflow is not ready after 120 s; see $(AIRFLOW_LOG)" >&2; exit 1; \
		fi; \
	fi; \
	for cmd in "dags reserialize" "dags unpause esg_pipeline" "dags trigger esg_pipeline"; do \
		out=$$("$(AIRFLOW_VENV)/bin/airflow" $$cmd 2>&1) || { echo "$$out" >&2; exit 1; }; \
	done
	@echo "Triggered  : esg_pipeline"
	@echo "Airflow UI : http://localhost:8080/dags/esg_pipeline"
	@echo "Credentials: admin / admin"
	@echo "Logs       : $(AIRFLOW_LOG)"
	@echo "Stop       : make airflow-stop"

# `standalone` stops its components only on Ctrl+C (SIGINT), which a background process
# ignores. So: find every standalone of this project (also ones left by earlier starts),
# record its whole process tree, SIGTERM the components (again after 10 s, which makes the
# scheduler stop waiting for tasks), SIGKILL whatever is left after 20 s, then stop standalone.
# standalone never reaps its exited components, so zombies (state Z) count as stopped.
airflow-stop:  ## Stop the background Airflow started by make airflow
	@parents=$$(pgrep -f "$(AIRFLOW_STANDALONE)"); \
	if [ -z "$$parents" ]; then echo "Airflow is not running."; exit 0; fi; \
	tree() { for p in "$$@"; do c=$$(pgrep -P $$p); if [ -n "$$c" ]; then echo $$c; tree $$c; fi; done; }; \
	running() { s=$$(ps -o stat= -p $$1 2>/dev/null | tr -d ' '); [ -n "$$s" ] && [ "$${s#Z}" = "$$s" ]; }; \
	procs=$$(tree $$parents); \
	components=$$(for p in $$parents; do pgrep -P $$p; done); \
	if [ -n "$$components" ]; then kill -TERM $$components 2>/dev/null; fi; \
	alive=; \
	for i in $$(seq 1 20); do \
		alive=$$(for p in $$procs; do running $$p && echo $$p; done); \
		if [ -z "$$alive" ]; then break; fi; \
		if [ $$i = 10 ]; then kill -TERM $$alive 2>/dev/null; fi; \
		sleep 1; \
	done; \
	if [ -n "$$alive" ]; then \
		echo "Forcing stop of:"; \
		for p in $$alive; do ps -o pid=,command= -p $$p | cut -c1-90; done; \
		kill -KILL $$alive 2>/dev/null; \
	fi; \
	kill -TERM $$parents 2>/dev/null; \
	echo "Airflow stopped."

# --- Quality ----------------------------------------------------------------
mlflow:  ## MLflow UI on http://localhost:5001 (5000 is taken by macOS AirPlay)
	uv run mlflow ui --backend-store-uri sqlite:///mlflow.db --port 5001
