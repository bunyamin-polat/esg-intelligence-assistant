"""The quality gate: limits from configs/eval_thresholds.yaml that the evaluations check with
`--check`, so `make eval` fails when a change makes the KPIs, the search, the answers, the
summaries, the entities or the understanding of questions worse."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import yaml

from esg import paths

THRESHOLDS = paths.ROOT / "configs" / "eval_thresholds.yaml"


def limits(section: str, wording: str, path: Path = THRESHOLDS) -> dict[str, dict[str, float]]:
    """{metric: {"min": x} or {"max": x}} for one evaluation and wording; empty if none."""
    config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return (config.get(section) or {}).get(wording) or {}


def failures(means: dict[str, Any], bounds: dict[str, dict[str, float]]) -> list[str]:
    """Each metric outside its limit, as text; empty when the gate passes."""
    out = []
    for metric, bound in bounds.items():
        value = means.get(metric)
        if value is None:
            out.append(f"{metric} missing")
        elif "min" in bound and value < bound["min"]:
            out.append(f"{metric} {value:.3f} < {bound['min']}")
        elif "max" in bound and value > bound["max"]:
            out.append(f"{metric} {value:.3f} > {bound['max']}")
    return out


def verdict(section: str, key: str, means: dict[str, Any], path: Path = THRESHOLDS) -> int:
    """The `--check` of an evaluation: print each metric outside its limit and return 1, else 0.
    An evaluation without limits fails too, so no gate passes for want of a threshold."""
    bounds = limits(section, key, path)
    problems = failures(means, bounds) if bounds else [f"no limits in {path.name}"]
    for problem in problems:
        print(f"GATE FAILED {section}.{key}: {problem}", file=sys.stderr)
    if not problems:
        shown = ", ".join(f"{m} {means[m]:.3f}" for m in bounds)
        print(f"gate {section}.{key} passed: {shown}")
    return 1 if problems else 0
