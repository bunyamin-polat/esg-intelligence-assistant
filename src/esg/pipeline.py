"""Run the build pipeline stages listed in configs/pipeline.yaml.

`make pipeline` runs this module; the Airflow DAG reads the same file, so the stages and what
each needs are defined once. A stage runs once the stages it needs are done, and stages that need
only finished ones run at the same time: KPI, index, entities and the summary all read only the
clean report. Each stage runs in its own process, as it does as an Airflow task, so stages that
run at once share nothing (the model calls' usage counter, say). An upload runs the same stages
for its one report the same way (`run_document`).
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

import yaml

from esg import paths

OnStage = Callable[[str, str], None]


@dataclass(frozen=True)
class Stage:
    name: str
    module: str
    gate: bool = False  # checks the catalogue: a failure stops the run (configs/pipeline.yaml)
    needs: tuple[str, ...] = ()  # the stages whose outputs it reads; by default the one before


def load_stages(path: Path = paths.PIPELINE) -> list[Stage]:
    """The stages in their listed order. A stage needs the one before it unless it names its
    `needs`, which must be listed before it."""
    with path.open(encoding="utf-8") as f:
        config = yaml.safe_load(f)
    stages: list[Stage] = []
    for entry in config["stages"]:
        before = [stage.name for stage in stages]
        needs = tuple(entry.get("needs", before[-1:]))
        if unknown := [name for name in needs if name not in before]:
            raise ValueError(f"stage {entry['name']} needs {unknown}, not listed before it")
        stages.append(
            Stage(entry["name"], entry["module"], gate=bool(entry.get("gate")), needs=needs)
        )
    return stages


def document_stages(path: Path = paths.PIPELINE) -> list[Stage]:
    """The stages that build one report's artifacts, ending with the database. The gates do not
    run for an upload: its PDF comes with it, and adding it registered and checked it."""
    return [stage for stage in load_stages(path) if not stage.gate]


def stage_names(gates: bool = False, path: Path = paths.PIPELINE) -> list[str]:
    """The stages a report's build runs: an upload's (it was added and checked), or with
    `gates` a catalogue report's, which is downloaded, registered and checked first."""
    return [stage.name for stage in (load_stages(path) if gates else document_stages(path))]


def waves(stages: list[Stage]) -> list[list[Stage]]:
    """The stages in groups that run one after another. A group's stages need only stages of
    earlier groups, so they run at the same time. A need that is not among `stages` (a gate,
    for an upload) counts as done."""
    level: dict[str, int] = {}
    for stage in stages:  # listed after what they need (load_stages checks)
        level[stage.name] = 1 + max((level[n] for n in stage.needs if n in level), default=-1)
    groups: list[list[Stage]] = [[] for _ in range(max(level.values(), default=-1) + 1)]
    for stage in stages:
        groups[level[stage.name]].append(stage)
    return groups


def command(stage: Stage, doc_id: str | None = None) -> list[str]:
    """The stage's process, for one report or for all; the database is always built from all."""
    cmd = [sys.executable, "-m", stage.module]
    return cmd + ["--docs", doc_id] if doc_id and stage.name != "build_db" else cmd


def run_process(cmd: list[str], prefix: str | None = None) -> int:
    """Run a stage's process in the project folder and return its exit code. With a `prefix`
    (stages running at once), each line it prints is printed with the prefix."""
    if prefix is None:
        return subprocess.run(cmd, cwd=paths.ROOT).returncode
    with subprocess.Popen(
        cmd,
        cwd=paths.ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=os.environ | {"PYTHONUNBUFFERED": "1"},  # lines as they come, not at the end
    ) as process:
        assert process.stdout is not None
        for line in process.stdout:
            print(f"{prefix}{line}", end="", flush=True)
        return process.wait()


def run_wave(wave: list[Stage], doc_id: str | None, on_stage: OnStage) -> list[tuple[Stage, int]]:
    """Run a group's stages at once, each in its own process, and return their exit codes.
    `on_stage(name, state)` hears "running" for each, then "done" or "failed" as each ends."""
    for stage in wave:
        on_stage(stage.name, "running")
    codes: dict[str, int] = {}
    with ThreadPoolExecutor(max_workers=len(wave)) as pool:
        futures = {
            pool.submit(
                run_process, command(stage, doc_id), f"[{stage.name}] " if len(wave) > 1 else None
            ): stage
            for stage in wave
        }
        for future in as_completed(futures):
            stage = futures[future]
            try:
                codes[stage.name] = future.result()
            except Exception as e:  # the process did not start: the stage failed
                print(f"stage {stage.name} did not run: {e}", file=sys.stderr)
                codes[stage.name] = 1
            on_stage(stage.name, "done" if codes[stage.name] == 0 else "failed")
    return [(stage, codes[stage.name]) for stage in wave]


def run_document(
    doc_id: str,
    on_stage: OnStage = lambda name, state: None,
    path: Path = paths.PIPELINE,
    gates: bool = False,
) -> None:
    """Build one report's artifacts, then the database: each stage in its own process for this
    report (`python -m <module> --docs <doc_id>`), at once where they need only finished stages.
    With `gates`, the report is downloaded, registered and checked first (a catalogue report
    added from the app); without, it starts at parsing (an upload, added and checked already).

    `on_stage(name, state)` hears "running", then "done" or "failed", for each stage. A stage
    that fails raises RuntimeError naming it once the stages running beside it are done; the
    stages after them do not run."""
    stages = load_stages(path) if gates else document_stages(path)
    for wave in waves(stages):
        failed = [(stage.name, code) for stage, code in run_wave(wave, doc_id, on_stage) if code]
        if len(failed) == 1:
            raise RuntimeError(f"stage {failed[0][0]} failed (exit {failed[0][1]})")
        if failed:
            raise RuntimeError(f"stages {', '.join(name for name, _ in failed)} failed")


def main(path: Path = paths.PIPELINE) -> int:
    """Run every stage. A failing download, register or validate stops the run: the catalogue
    is not fit to build from. A later stage that fails for some reports (each stage goes on with
    the others) does not: the next stages and the database are built from what succeeded, and
    the run ends with 1 and the stages that failed."""
    failed = []
    for wave in waves(load_stages(path)):
        print(f"--- {', '.join(stage.name for stage in wave)}", flush=True)
        for stage, code in run_wave(wave, None, lambda name, state: None):
            if code == 0:
                continue
            print(f"stage {stage.name} failed (exit {code})", file=sys.stderr)
            if stage.gate:
                return code
            failed.append(stage.name)
    if failed:
        print(f"finished; stages with failed reports: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
