"""How an evaluation logs a run to MLflow (`make mlflow` to browse them)."""

from __future__ import annotations

from importlib.metadata import version
from typing import Any

from esg import tracing


def log(
    experiment: str,
    name: str,
    params: dict[str, Any],
    metrics: dict[str, float],
    files: dict[str, dict[str, Any]] | None = None,
) -> str:
    """One run with its parameters, the package's version, its metrics and `files` (file name ->
    the JSON to keep in it); the run's id."""
    mlflow = tracing.store(experiment)
    with mlflow.start_run(run_name=name) as run:
        mlflow.log_params(params | {"package_version": version("esg-intelligence-assistant")})
        mlflow.log_metrics(metrics)
        for file, content in (files or {}).items():
            mlflow.log_dict(content, file)
        return run.info.run_id
