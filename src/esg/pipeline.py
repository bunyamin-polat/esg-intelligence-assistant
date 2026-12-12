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


def load_stages(path: Path = paths.PIPELINE) -> list[Stage]:
    with path.open(encoding="utf-8") as f:
        config = yaml.safe_load(f)
    return [Stage(name=stage["name"], module=stage["module"]) for stage in config["stages"]]


# Not run for an upload: its PDF comes with it, and adding it registered and checked it.
NOT_PER_DOCUMENT = frozenset({"download", "register", "validate"})


def document_stages(path: Path = paths.PIPELINE) -> list[Stage]:
    """The stages that build one report's artifacts, ending with the database."""
    return [stage for stage in load_stages(path) if stage.name not in NOT_PER_DOCUMENT]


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
    for stage in load_stages(path):
        print(f"--- {stage.name}", flush=True)
        result = subprocess.run([sys.executable, "-m", stage.module], cwd=paths.ROOT)
        if result.returncode != 0:
            print(f"stage {stage.name} failed (exit {result.returncode})", file=sys.stderr)
            return result.returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
