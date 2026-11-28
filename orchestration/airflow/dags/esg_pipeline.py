"""Build pipeline of the ESG Intelligence Assistant: download -> register -> validate.

Each task runs one stage module in the project environment (`uv run python -m ...`), the
same command `make pipeline` uses. Airflow only orchestrates and shows the runs; the work
and its dependencies stay in the project. The DAG runs once automatically on initial setup
(`schedule="@once"`) and is re-triggered whenever `make airflow` is run after code or data
changes.
"""

from pathlib import Path

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

PROJECT_ROOT = Path(__file__).resolve().parents[3]

# Stage modules in run order; each task waits for the one before it.
STAGES = {
    "download": "esg.ingestion.download",
    "register": "esg.ingestion.register",
    "validate": "esg.ingestion.validate",
}

with DAG(
    dag_id="esg_pipeline",
    schedule="@once",
    max_active_runs=1,  # stages write shared files under data/
    tags=["esg", "build"],
    doc_md=__doc__,
):
    previous = None
    for task_id, module in STAGES.items():
        task = BashOperator(
            task_id=task_id,
            bash_command=f"uv run python -m {module}",
            cwd=str(PROJECT_ROOT),
        )
        if previous is not None:
            previous >> task
        previous = task
