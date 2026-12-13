"""Run the build pipeline stages in the order listed in configs/pipeline.yaml.

`make pipeline` runs this module; the Airflow DAG reads the same file, so the stage order is
defined once. Each stage runs in its own process, as it does as an Airflow task. An upload runs
the same stages for its one report inside the app's process (`run_document`).
"""

from __future__ import annotations

import importlib
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import yaml

from esg import paths


@dataclass(frozen=True)
class Stage:
    name: str
    module: str
    gate: bool = False  # checks the catalogue: a failure stops the run (configs/pipeline.yaml)


def load_stages(path: Path = paths.PIPELINE) -> list[Stage]:
    with path.open(encoding="utf-8") as f:
        config = yaml.safe_load(f)
    return [
        Stage(name=stage["name"], module=stage["module"], gate=bool(stage.get("gate")))
        for stage in config["stages"]
    ]


def document_stages(path: Path = paths.PIPELINE) -> list[Stage]:
    """The stages that build one report's artifacts, ending with the database. The gates do not
    run for an upload: its PDF comes with it, and adding it registered and checked it."""
    return [stage for stage in load_stages(path) if not stage.gate]


def run_document(
    doc_id: str,
    on_stage: Callable[[str, str], None] = lambda name, state: None,
    path: Path = paths.PIPELINE,
) -> None:
    """Build one report's artifacts in this process, stage by stage, then the database.

    `on_stage(name, state)` hears "running", then "done" or "failed", for each stage. A stage
    that fails raises RuntimeError naming it; the stages after it do not run."""
    for stage in document_stages(path):
        on_stage(stage.name, "running")
        try:
            module = importlib.import_module(stage.module)
            code = module.main() if stage.name == "build_db" else module.main(["--docs", doc_id])
        except (Exception, SystemExit) as e:  # argparse exits on a bad --docs
            on_stage(stage.name, "failed")
            raise RuntimeError(f"stage {stage.name} failed: {e}") from e
        if code != 0:
            on_stage(stage.name, "failed")
            raise RuntimeError(f"stage {stage.name} failed (exit {code})")
        on_stage(stage.name, "done")


def main(path: Path = paths.PIPELINE) -> int:
    """Run every stage. A failing download, register or validate stops the run: the catalogue
    is not fit to build from. A later stage that fails for some reports (each stage goes on with
    the others) does not: the next stages and the database are built from what succeeded, and
    the run ends with 1 and the stages that failed."""
    failed = []
    for stage in load_stages(path):
        print(f"--- {stage.name}", flush=True)
        result = subprocess.run([sys.executable, "-m", stage.module], cwd=paths.ROOT)
        if result.returncode == 0:
            continue
        print(f"stage {stage.name} failed (exit {result.returncode})", file=sys.stderr)
        if stage.gate:
            return result.returncode
        failed.append(stage.name)
    if failed:
        print(f"finished; stages with failed reports: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
