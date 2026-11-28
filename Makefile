.DEFAULT_GOAL := help
.PHONY: help setup lint format test check pipeline validate-data mlflow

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

# --- Quality ----------------------------------------------------------------
mlflow:  ## MLflow UI on http://localhost:5001 (5000 is taken by macOS AirPlay)
	uv run mlflow ui --backend-store-uri sqlite:///mlflow.db --port 5001
