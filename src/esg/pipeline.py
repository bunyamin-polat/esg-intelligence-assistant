"""Run the build pipeline stages in the order listed in configs/pipeline.yaml.

`make pipeline` runs this module; the Airflow DAG reads the same file, so the stage order is
defined once. Each stage runs in its own process, as it does as an Airflow task.
"""

from __future__ import annotations

import subprocess
import sys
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
