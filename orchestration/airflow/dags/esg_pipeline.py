"""Build pipeline of the ESG Intelligence Assistant: one task per stage in configs/pipeline.yaml.

Each task runs one stage module in the project environment (`uv run python -m ...`), the
same command `make pipeline` runs; both read the stage order from configs/pipeline.yaml.
Airflow only orchestrates and shows the runs; the work and its dependencies stay in the
project. The DAG has no schedule: `make airflow` triggers a run, e.g. after code or data
changes.
"""

from pathlib import Path

import yaml
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG, chain

PROJECT_ROOT = Path(__file__).resolve().parents[3]
PIPELINE = PROJECT_ROOT / "configs" / "pipeline.yaml"
STAGES = yaml.safe_load(PIPELINE.read_text(encoding="utf-8"))["stages"]

with DAG(
    dag_id="esg_pipeline",
    schedule=None,
    max_active_runs=1,  # stages write shared files under data/
    tags=["esg", "build"],
    doc_md=__doc__,
):
    # Each task waits for the one before it.
    chain(
        *(
            BashOperator(
                task_id=stage["name"],
                bash_command=f"uv run python -m {stage['module']}",
                cwd=str(PROJECT_ROOT),
            )
            for stage in STAGES
        )
    )
