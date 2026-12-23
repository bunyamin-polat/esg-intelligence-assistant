"""Build pipeline of the ESG Intelligence Assistant: one task per stage in configs/pipeline.yaml.

Each task runs one stage module in the project environment (`uv run python -m ...`), the
same command `make pipeline` runs; both read the stages, and what each needs, from
configs/pipeline.yaml. Airflow only orchestrates and shows the runs; the work and its
dependencies stay in the project. KPI, index, entities and the summary need only the clean
report, so they run side by side, and the database waits for all four. A stage that fails for
some reports does not hold back the stages after it (they build from the reports that
succeeded); the run still ends as failed. The DAG has no schedule: `make airflow` triggers a
run, e.g. after code or data changes.
"""

from pathlib import Path

import yaml
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

PROJECT_ROOT = Path(__file__).resolve().parents[3]
PIPELINE = PROJECT_ROOT / "configs" / "pipeline.yaml"
STAGES = yaml.safe_load(PIPELINE.read_text(encoding="utf-8"))["stages"]
GATES = {stage["name"] for stage in STAGES if stage.get("gate")}


def needs(i: int) -> list[str]:
    """The stages a stage waits for: its `needs`, else the one before it (as esg.pipeline)."""
    return STAGES[i].get("needs", [STAGES[i - 1]["name"]] if i else [])


def trigger_rule(i: int) -> str:
    """A gate (a catalogue check), and the stage after one, wait for success. A stage after
    report-building stages also runs when they failed for some reports (they went on with the
    others), but not when a gate failed before them, which skips them: "one_done" for one stage
    (Airflow skips it when its upstream neither succeeded nor failed), "none_skipped" for several
    (waits for all and skips when one was skipped)."""
    waits_for = needs(i)
    if not waits_for or STAGES[i].get("gate") or GATES & set(waits_for):
        return "all_success"
    return "one_done" if len(waits_for) == 1 else "none_skipped"


with DAG(
    dag_id="esg_pipeline",
    schedule=None,
    max_active_runs=1,  # stages write shared files under data/
    tags=["esg", "build"],
    doc_md=__doc__,
):
    tasks = {
        stage["name"]: BashOperator(
            task_id=stage["name"],
            bash_command=f"uv run python -m {stage['module']}",
            cwd=str(PROJECT_ROOT),
            trigger_rule=trigger_rule(i),
        )
        for i, stage in enumerate(STAGES)
    }
    for i, stage in enumerate(STAGES):
        for name in needs(i):
            tasks[name] >> tasks[stage["name"]]
    # The run shows as failed when any stage failed, though the stages after it went on
    # (Airflow's watcher pattern: a run takes the state of its last task otherwise).
    list(tasks.values()) >> BashOperator(task_id="any_stage_failed", bash_command="exit 1",
                                         trigger_rule="one_failed")  # fmt: skip
