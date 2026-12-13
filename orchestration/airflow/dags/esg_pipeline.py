"""Build pipeline of the ESG Intelligence Assistant: one task per stage in configs/pipeline.yaml.

Each task runs one stage module in the project environment (`uv run python -m ...`), the
same command `make pipeline` runs; both read the stage order from configs/pipeline.yaml.
Airflow only orchestrates and shows the runs; the work and its dependencies stay in the
project. A stage that fails for some reports does not hold back the stages after it (they build
from the reports that succeeded); the run still ends as failed. The DAG has no schedule:
`make airflow` triggers a run, e.g. after code or data changes.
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
    # Each task waits for the one before it. A gate (a catalogue check) must succeed. A stage that
    # follows another report-building stage also runs when that one failed for some reports
    # ("one_done": it went on with the others); it does not run when a gate failed before.
    tasks = [
        BashOperator(
            task_id=stage["name"],
            bash_command=f"uv run python -m {stage['module']}",
            cwd=str(PROJECT_ROOT),
            trigger_rule="one_done" if i and not (stage.get("gate") or STAGES[i - 1].get("gate"))
            else "all_success",
        )
        for i, stage in enumerate(STAGES)
    ]  # fmt: skip
    chain(*tasks)
    # The run shows as failed when any stage failed, though the stages after it went on
    # (Airflow's watcher pattern: a run takes the state of its last task otherwise).
    tasks >> BashOperator(task_id="any_stage_failed", bash_command="exit 1",
                          trigger_rule="one_failed")  # fmt: skip
