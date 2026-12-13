"""Experiment E20: does running a stage's model calls in parallel keep its results, and how much
faster is it? `python -m esg.eval.parallel --docs nvidia_fy2025_sr --workers 1 4`

For each report, the KPI, entity and summary stages run once per number of parallel calls, in
the same session, from the same clean elements; nothing is written to data/processed. A run
records each stage's seconds, calls, retries, timeouts, slowest call and cost, and how far its
results agree with the first run's: KPI values (metric, year, value, page), entities (label,
name) and the summary's topics and targets, as overlap (intersection over union). Two
sequential runs differ a little too, because a provider does not always answer the same, so the
first run's agreement with itself is not 1 by definition; a second sequential run shows it.

Rule, fixed before the run: parallel calls become the default when each stage's agreement with
the sequential run is at least that of a second sequential run minus 0.05, and the three stages
together run at least twice as fast. Logged to MLflow (experiment `parallel_calls`).
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Callable, Iterable
from importlib.metadata import version
from typing import Any

from esg import paths
from esg.extraction import llm

EXPERIMENT = "parallel_calls"
STAGES = ("kpi", "entities", "summary")


def overlap(a: Iterable[Any], b: Iterable[Any]) -> float:
    a, b = set(a), set(b)
    return len(a & b) / len(a | b) if a | b else 1.0


def run_stages(doc_id: str, stages: tuple[str, ...] = STAGES) -> dict[str, dict[str, Any]]:
    """Each chosen stage's results as comparable sets, with its seconds and usage."""
    from esg.extraction import kpi
    from esg.ner import entities
    from esg.summarization import summaries

    def timed(fn: Callable[[], Any]) -> tuple[Any, float, dict[str, float]]:
        llm.USAGE.clear()
        start = time.perf_counter()
        out = fn()
        return out, time.perf_counter() - start, llm.usage_metrics()

    out: dict[str, dict[str, Any]] = {}
    if "kpi" in stages:
        records, seconds, usage = timed(lambda: kpi.extract_report(doc_id)[0])
        items = {(r["metric"], r["fiscal_year"], r["value_std"], r["page"]) for r in records}
        out["kpi"] = {"items": items, "seconds": seconds, "usage": usage}
    if "entities" in stages:
        found, seconds, usage = timed(lambda: entities.extract_report(doc_id)[0])
        items = {(e.label, e.name.casefold()) for e in found}
        out["entities"] = {"items": items, "seconds": seconds, "usage": usage}
    if "summary" in stages:
        summary, seconds, usage = timed(lambda: summaries.summarize_report(doc_id)[0])
        items = {("topic", t["topic"]) for t in summary["topics"]} | {
            ("target", t["topic"], t["target_year"], t["target_value"]) for t in summary["targets"]
        }
        out["summary"] = {"items": items, "seconds": seconds, "usage": usage}
    return out


def log_to_mlflow(params: dict[str, Any], metrics: dict[str, float]) -> None:
    import mlflow  # slow to import; only needed when a run is logged

    default = f"sqlite:///{paths.ROOT / 'mlflow.db'}"
    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", default))
    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run(run_name=f"{params['doc_id']} · {params['workers']} at once"):
        mlflow.log_params(params | {"package_version": version("esg-intelligence-assistant")})
        mlflow.log_metrics(metrics)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--docs", nargs="+", default=["nvidia_fy2025_sr"])
    parser.add_argument(
        "--workers", nargs="+", type=int, default=[1, 1, 4],
        help="parallel calls per run; the first run is the reference",
    )  # fmt: skip
    parser.add_argument("--stages", nargs="+", choices=STAGES, default=list(STAGES))
    args = parser.parse_args(argv)
    stages = tuple(args.stages)
    for doc_id in args.docs:
        first: dict[str, dict[str, Any]] | None = None
        for workers in args.workers:
            os.environ["ESG_LLM_PARALLEL_CALLS"] = str(workers)
            run = run_stages(doc_id, stages)
            first = first or run
            metrics: dict[str, float] = {}
            for stage in stages:
                agree = overlap(run[stage]["items"], first[stage]["items"])
                usage = run[stage]["usage"]
                metrics |= {
                    f"{stage}_agreement": round(agree, 3),
                    f"{stage}_seconds": round(run[stage]["seconds"], 1),
                    f"{stage}_items": len(run[stage]["items"]),
                } | {f"{stage}_{k.removeprefix('usage_')}": v for k, v in usage.items()}
                print(
                    f"{doc_id} · {workers} at once · {stage}: agreement {agree:.3f},"
                    f" {run[stage]['seconds']:.0f} s, {usage.get('usage_calls', 0):.0f} calls,"
                    f" {usage.get('usage_retries', 0):.0f} retries, slowest"
                    f" {usage.get('usage_max_seconds', 0):.0f} s,"
                    f" ${usage.get('usage_cost_usd', 0):.3f}"
                )  # fmt: skip
            metrics["seconds"] = round(sum(run[s]["seconds"] for s in stages), 1)
            log_to_mlflow(
                {"doc_id": doc_id, "workers": workers, "stages": ",".join(stages)}, metrics
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
