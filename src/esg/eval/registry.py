"""The register of experiments (T178): every experiment of eval/experiments.yaml with its
decisions, its section of docs/evaluation.md and the MLflow runs behind it, written to
docs/experiments.md.

    uv run python -m esg.eval.registry           # write docs/experiments.md
    uv run python -m esg.eval.registry --check   # fail when the file is out of date

The figures stay in docs/evaluation.md, where each experiment explains them; the register ties
each result to the decisions that cite it and to the runs it was measured with, and lists the
MLflow experiments no listed experiment names. Without the MLflow store (a fresh clone) the
runs read "no MLflow store".
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from esg import paths

REGISTER = paths.EVAL / "experiments.yaml"
OUT = paths.ROOT / "docs" / "experiments.md"
EVALUATION = paths.ROOT / "docs" / "evaluation.md"
UNUSED = ("Default",)  # MLflow's own experiment


def load(path: Path = REGISTER) -> list[dict[str, Any]]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))["experiments"]


def store_path() -> Path:
    uri = os.environ.get("MLFLOW_TRACKING_URI", "")
    if uri.startswith("sqlite:///"):
        found = Path(uri.removeprefix("sqlite:///"))
        return found if found.is_absolute() else paths.ROOT / found
    return paths.ROOT / "mlflow.db"


def mlflow_runs(db: Path) -> dict[str, tuple[int, str, str]] | None:
    """Each MLflow experiment's runs: how many, the first and the last day; None without a store."""
    if not db.exists():
        return None
    query = (
        "select e.name, count(r.run_uuid), min(r.start_time), max(r.start_time) from experiments e"
        " left join runs r on r.experiment_id = e.experiment_id group by e.name"
    )
    with closing(sqlite3.connect(db)) as con:
        rows = con.execute(query).fetchall()

    def day(ms: int | None) -> str:
        return datetime.fromtimestamp(ms / 1000, UTC).date().isoformat() if ms else ""

    return {name: (n, day(first), day(last)) for name, n, first, last in rows}


def anchor(heading: str) -> str:
    """The GitHub anchor of a heading."""
    return re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")


def sections(path: Path = EVALUATION) -> list[str]:
    return [line[3:].strip() for line in path.read_text(encoding="utf-8").splitlines()
            if line.startswith("## ")]  # fmt: skip


def render(experiments: list[dict[str, Any]], runs: dict[str, tuple[int, str, str]] | None) -> str:
    lines = [
        "# Experiments",
        "",
        "Every experiment of the project with its decisions, its section of",
        "[`evaluation.md`](evaluation.md) and the MLflow runs it was measured with. Written by",
        "`uv run python -m esg.eval.registry` from",
        "[`eval/experiments.yaml`](../eval/experiments.yaml) and the MLflow store",
        "(`make mlflow` to browse the runs); do not edit by hand.",
        "",
        "| Experiment | Area | Question | Chosen | Decisions | MLflow runs |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    named: set[str] = set()
    for e in experiments:
        named.update(e["mlflow"])
        if runs is None:
            measured = "no MLflow store"
        elif not e["mlflow"]:
            measured = "none (scored without MLflow)"
        else:
            parts = []
            for name in e["mlflow"]:
                n, first, last = runs.get(name, (0, "", ""))
                parts.append(f"`{name}` {n}" + (f" ({first} – {last})" if n else ""))
            measured = "; ".join(parts)
        link = f"[{e['id']}](evaluation.md#{anchor(e['section'])})"
        lines.append(
            f"| {link} | {e['area']} | {e['question']} | {e['chosen']} | "
            f"{', '.join(e['decisions'])} | {measured} |"
        )
    if runs is not None:
        others = sorted(n for n in runs if n not in named and n not in UNUSED and runs[n][0])
        if others:
            lines += ["", "MLflow experiments no experiment above names: "
                      + ", ".join(f"`{n}` ({runs[n][0]} runs)" for n in others) + "."]  # fmt: skip
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write the register of experiments (T178).")
    parser.add_argument(
        "--check", action="store_true", help="fail when docs/experiments.md is stale"
    )
    args = parser.parse_args(argv)
    text = render(load(), mlflow_runs(store_path()))
    if args.check:
        if not OUT.exists() or OUT.read_text(encoding="utf-8") != text:
            print(f"{OUT.name} is out of date: run python -m esg.eval.registry", file=sys.stderr)
            return 1
        return 0
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT} ({len(load())} experiments)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
