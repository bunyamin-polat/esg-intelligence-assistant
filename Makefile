.DEFAULT_GOAL := help
.PHONY: help setup lint format test check pipeline validate-data airflow-setup airflow mlflow

help:  ## List available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-14s %s\n", $$1, $$2}'

# --- Code -------------------------------------------------------------------
setup:  ## Create the Python 3.12 env and install all dependencies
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
AIRFLOW_CONSTRAINTS := https://raw.githubusercontent.com/apache/airflow/constraints-$(AIRFLOW_VERSION)/constraints-3.12.txt
AIRFLOW_ENV := PATH=$(AIRFLOW_VENV)/bin:$$PATH \
	AIRFLOW_HOME=$(AIRFLOW_HOME) \
	AIRFLOW__CORE__DAGS_FOLDER=$(CURDIR)/orchestration/airflow/dags \
	AIRFLOW__CORE__LOAD_EXAMPLES=False \
	AIRFLOW__USAGE_DATA_COLLECTION__ENABLED=False \
	SCARF_ANALYTICS=false

airflow-setup:  ## Install Airflow into its own venv under .airflow/ (once, ~1-2 min)
	uv venv --python 3.12 --allow-existing $(AIRFLOW_VENV)
	uv pip install --python $(AIRFLOW_VENV) "apache-airflow==$(AIRFLOW_VERSION)" \
		--constraint $(AIRFLOW_CONSTRAINTS)

airflow:  ## Airflow UI on http://localhost:8080 (login: admin, password printed on start)
	$(AIRFLOW_ENV) $(AIRFLOW_VENV)/bin/airflow standalone

# --- Quality ----------------------------------------------------------------
mlflow:  ## MLflow UI on http://localhost:5001 (5000 is taken by macOS AirPlay)
	uv run mlflow ui --backend-store-uri sqlite:///mlflow.db --port 5001
