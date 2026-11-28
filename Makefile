.DEFAULT_GOAL := help
.PHONY: help setup lint format test check pipeline validate-data airflow airflow-stop mlflow

help:  ## List available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-14s %s\n", $$1, $$2}'

# --- Code -------------------------------------------------------------------
setup:  ## Create the project Python 3.12 env and the isolated Airflow env
	uv sync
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
pipeline:  ## Run the stages in order without Airflow: download, register, validate
	uv run python -m esg.ingestion.download
	uv run python -m esg.ingestion.register
	uv run python -m esg.ingestion.validate

validate-data:  ## Check manifest, PDFs and registry (errors fail, warnings are listed)
	uv run python -m esg.ingestion.validate

# --- Orchestration ----------------------------------------------------------
# Airflow lives in its own venv under .airflow/, installed with the official constraints
# file, so its pinned packages never mix with the project environment. Its tasks call
# `uv run` in the project environment. The venv's bin/ goes on PATH because `standalone`
# starts its components as `airflow ...` subprocesses.
AIRFLOW_VERSION := 3.4.0
AIRFLOW_HOME := $(CURDIR)/.airflow
AIRFLOW_VENV := $(AIRFLOW_HOME)/venv
AIRFLOW_LOG := $(AIRFLOW_HOME)/standalone.log
AIRFLOW_PID := $(AIRFLOW_HOME)/standalone.pid
AIRFLOW_CONSTRAINTS := https://raw.githubusercontent.com/apache/airflow/constraints-$(AIRFLOW_VERSION)/constraints-3.12.txt
AIRFLOW_ENV := PATH="$(AIRFLOW_VENV)/bin:$$PATH" \
	AIRFLOW_HOME="$(AIRFLOW_HOME)" \
	AIRFLOW__API__HOST=127.0.0.1 \
	AIRFLOW__CORE__DAGS_FOLDER="$(CURDIR)/orchestration/airflow/dags" \
	AIRFLOW__CORE__DAGS_ARE_PAUSED_AT_CREATION=False \
	AIRFLOW__CORE__LOAD_EXAMPLES=False \
	AIRFLOW__USAGE_DATA_COLLECTION__ENABLED=False \
	SCARF_ANALYTICS=false

airflow:  ## Start Airflow in the background (if needed) and trigger esg_pipeline on http://localhost:8080
	@export $(AIRFLOW_ENV); \
	mkdir -p "$(AIRFLOW_HOME)"; \
	printf '{"admin": "admin"}\n' > "$(AIRFLOW_HOME)/simple_auth_manager_passwords.json.generated"; \
	if curl -fsS -m 5 http://127.0.0.1:8080/api/v2/monitor/health >/dev/null 2>&1; then \
		echo "Airflow is already running."; \
	elif nc -z 127.0.0.1 8080 >/dev/null 2>&1; then \
		echo "Port 8080 is in use by another program, not Airflow." >&2; exit 1; \
	else \
		nohup "$(AIRFLOW_VENV)/bin/airflow" standalone > "$(AIRFLOW_LOG)" 2>&1 < /dev/null & \
		echo $$! > "$(AIRFLOW_PID)"; \
		echo "Starting Airflow in the background (PID $$(cat "$(AIRFLOW_PID)"))..."; \
		for _ in $$(seq 1 120); do \
			if grep -q "Airflow is ready" "$(AIRFLOW_LOG)"; then break; fi; \
			if ! kill -0 $$(cat "$(AIRFLOW_PID)") 2>/dev/null; then \
				cat "$(AIRFLOW_LOG)" >&2; exit 1; \
			fi; \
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

# `standalone` stops its components only on Ctrl+C (SIGINT), and a process started in the
# background ignores SIGINT. So stop the components first (SIGTERM), then standalone itself.
airflow-stop:  ## Stop the background Airflow started by make airflow
	@pid=$$(cat "$(AIRFLOW_PID)" 2>/dev/null); \
	if [ -z "$$pid" ] || ! ps -p $$pid -o command= 2>/dev/null | grep -q "airflow standalone"; then \
		echo "No Airflow started by make airflow is running."; rm -f "$(AIRFLOW_PID)"; exit 0; \
	fi; \
	children=$$(pgrep -P $$pid); \
	if [ -n "$$children" ]; then kill -TERM $$children; fi; \
	for _ in $$(seq 1 30); do \
		alive=; for c in $$children; do kill -0 $$c 2>/dev/null && alive=1; done; \
		if [ -z "$$alive" ]; then break; fi; \
		sleep 1; \
	done; \
	kill -TERM $$pid 2>/dev/null; rm -f "$(AIRFLOW_PID)"; \
	if [ -n "$$alive" ]; then echo "Airflow components still stopping: $$children" >&2; exit 1; fi; \
	echo "Airflow stopped."

# --- Quality ----------------------------------------------------------------
mlflow:  ## MLflow UI on http://localhost:5001 (5000 is taken by macOS AirPlay)
	uv run mlflow ui --backend-store-uri sqlite:///mlflow.db --port 5001
