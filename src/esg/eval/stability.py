"""How stable the KPI mapper is: the tables of eval/kpi_stability.yaml mapped several times
(experiment E21). The same table should give the same values every time; T131 found two runs
of the corpus differing in about 33 of 475 values.

For each table, the share of runs that gave its most common set of values; and the count of
tables every run agreed on. The role settings can be overridden as in `esg.eval.kpi`
(`--providers`, `--reasoning-effort`, `--votes`). Logged to MLflow (experiment kpi-stability).

    uv run python -m esg.eval.stability --repeats 5 --reasoning-effort none
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

from esg import paths, viewer
from esg.eval.kpi import values_of
from esg.extraction import llm
from esg.extraction.schema import load_schema

TABLES = paths.EVAL / "kpi_stability.yaml"  # beside the gold sets, not among them
EXPERIMENT = "kpi-stability"


def load_tables(path: Path = TABLES) -> list[dict[str, Any]]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))["tables"]


def agreement(outcomes: list[frozenset]) -> float:
    """The share of runs that gave the most common outcome."""
    return Counter(outcomes).most_common(1)[0][1] / len(outcomes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Map the same KPI tables several times.")
    parser.add_argument("--repeats", type=int, default=5, help="runs per table (default 5)")
    parser.add_argument("--providers", nargs="+", metavar="SLUG", help="only these, in order")
    parser.add_argument("--reasoning-effort", help="`none` switches reasoning off")
    parser.add_argument("--votes", type=int, help="ask each table N times and keep the majority")
    parser.add_argument("--prompt", help="a mapper prompt file in prompts/ (default: configs)")
    parser.add_argument("--label", default="", help="a name for the MLflow run")
    parser.add_argument("--no-mlflow", action="store_true", help="print only, log no run")
    args = parser.parse_args(argv)
    overrides = {
        k: v
        for k, v in (
            ("providers", args.providers),
            ("reasoning_effort", args.reasoning_effort),
            ("votes", args.votes),
        )
        if v is not None
    }
    schema = load_schema()
    tables = load_tables()
    elements = {t["doc_id"]: viewer.read_clean(t["doc_id"])[0] for t in tables}
    missing = sorted(doc for doc, found in elements.items() if not found)
    if missing:
        print(f"no clean output for {', '.join(missing)}; run the pipeline first", file=sys.stderr)
        return 1

    def run(job: tuple[int, dict]) -> frozenset:
        _, table = job
        found = llm.extract(
            llm.MAPPER,
            table["doc_id"],
            elements[table["doc_id"]],
            schema,
            Counter(),
            {table["page"]},
            prompt=args.prompt,
            overrides=overrides,
        )
        return frozenset(values_of(found))

    llm.USAGE.clear()
    start = time.perf_counter()
    jobs = [(i, t) for i, t in enumerate(tables) for _ in range(args.repeats)]
    # one table at a time: reading a table may open its PDF, and pdfium is not thread-safe; the
    # calls of one table (`--votes`) still run at once. Run settings side by side as processes.
    outcomes = [run(job) for job in jobs]
    seconds = time.perf_counter() - start
    scores = []
    for i, table in enumerate(tables):
        mine = [o for (j, _), o in zip(jobs, outcomes, strict=True) if j == i]
        scores.append(agreement(mine))
        sizes = Counter(len(o) for o in mine)
        print(
            f"{table['doc_id']} p.{table['page']}: agreement {scores[-1]:.2f},"
            f" {len(set(mine))} distinct outcomes, values per run {dict(sorted(sizes.items()))}"
        )
    usage = llm.usage_metrics()
    mean = sum(scores) / len(scores)
    stable = sum(s == 1.0 for s in scores)
    print(
        f"{args.label or overrides or 'configs/models.yaml'}: mean agreement {mean:.3f},"
        f" {stable} of {len(tables)} tables stable, {seconds:.0f} s,"
        f" ${usage.get('usage_cost_usd', 0):.3f}, re-asked {usage.get('usage_reasked', 0):.0f}"
    )
    if not args.no_mlflow:
        import mlflow  # imported here: only logged runs need it

        default = f"sqlite:///{paths.ROOT / 'mlflow.db'}"
        mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", default))
        mlflow.set_experiment(EXPERIMENT)
        config = llm.model_config() | overrides
        with mlflow.start_run(run_name=args.label or None):
            mlflow.log_params(
                {f"model_{k}": v for k, v in config.items() if k != "prompts"}
                | {"repeats": args.repeats, "tables": len(tables), "prompt": args.prompt or ""}
            )
            mlflow.log_metrics(
                {"mean_agreement": mean, "stable_tables": stable, "seconds": seconds}
                | {k: v for k, v in usage.items() if k.startswith("usage_")}
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
