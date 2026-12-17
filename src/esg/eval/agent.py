"""E26: compare fixed KPI graph, enriched workflow, and bounded tool-calling agent
(`python -m esg.eval.agent`).

Evaluates three architectures using the same model (`Qwen3.8 27B`), SQLite database, and retrieval
index (no web search, D105) on:
- `esg5`: 17 single-step cross-report KPI questions (regression / overhead check);
- `esg5_multihop`: 15 structured `targets`/`entities`, true 2-hop dependent, and unanswerable
  questions (`eval/agent/esg5_multihop.yaml`).

Logs every (dataset, system) run to MLflow (experiment `workflow_vs_agent`).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import defaultdict
from collections.abc import Sequence
from functools import partial
from importlib.metadata import version
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict

from esg import paths
from esg.eval import corpus as corpus_eval
from esg.eval.answers import CHANGE_TOLERANCE, TOLERANCE, numbers_in, supported
from esg.extraction import llm
from esg.qa import agent as qa_agent
from esg.qa import graph

AGENT_EVAL_DIR = paths.EVAL / "agent"
EXPERIMENT = "workflow_vs_agent"
SYSTEMS = ("graph", "workflow_rich", "bounded_agent")


class MultiHopQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    category: Literal["structured_db", "multi_hop", "unanswerable"]
    question: str
    key_facts: tuple[str, ...] = ()
    any_of_facts: tuple[tuple[str, ...], ...] = ()
    forbidden_facts: tuple[str, ...] = ()
    amounts: tuple[tuple[float, ...], ...] = ()
    changes: tuple[float, ...] = ()
    evidence: tuple[str, ...] = ()  # "doc_id page" where each fact stands, for the jury check


class MultiHopBenchmark(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    status: str
    scope: tuple[str, ...]
    questions: tuple[MultiHopQuestion, ...]


def load_multihop(
    name: str = "esg5_multihop", base_dir: Path = AGENT_EVAL_DIR
) -> MultiHopBenchmark:
    raw = yaml.safe_load((base_dir / f"{name}.yaml").read_text(encoding="utf-8"))
    return MultiHopBenchmark.model_validate(raw)


def score_multihop(q: MultiHopQuestion, ans: graph.GraphAnswer) -> dict[str, Any]:
    """Deterministic scoring of a multi-hop / structured DB / unanswerable question."""
    route = getattr(ans, "route", None) or {}
    row: dict[str, Any] = {
        "seconds": float(ans.seconds),
        "valid": ans.valid,
        "found": ans.found,
        "verified": float(bool(getattr(ans, "verified", True))),
        "tool_steps": float(route.get("tool_steps", 1 if route else 0)),
        "tool_calls": float(route.get("tool_calls", 1 if route else 0)),
    }
    if q.category == "unanswerable":
        row["correctness"] = 0.0 if ans.found else 1.0
        return row
    row["false_abstention"] = 0.0 if ans.found else 1.0
    if not ans.found:
        row["correctness"] = 0.0
        return row
    low = ans.answer.lower()
    stated = [float(n.replace(",", "")) for n in numbers_in(ans.answer)]
    checks: list[bool] = [f.lower() in low for f in q.key_facts]
    checks += [any(opt.lower() in low for opt in group) for group in q.any_of_facts]
    checks += [
        any(abs(x - a) <= TOLERANCE * max(abs(a), 1e-9) for a in group for x in stated)
        for group in q.amounts
    ]
    checks += [any(abs(abs(x) - abs(c)) <= CHANGE_TOLERANCE for x in stated) for c in q.changes]
    checks += [f.lower() not in low for f in q.forbidden_facts]
    row["correctness"] = sum(checks) / len(checks) if checks else 0.0
    nums = numbers_in(ans.answer)
    if nums:
        source = graph.report_lines(
            list({s.doc_id for s in ans.sources.values() if hasattr(s, "doc_id")})
        )
        full_ctx = source + "\n" + ans.context_text
        row["numeric_faithfulness"] = sum(supported(n, full_ctx) for n in nums) / len(nums)
    return row


def aggregate_rows(rows: Sequence[dict[str, Any]]) -> dict[str, float]:
    keys = (
        "correctness",
        "false_abstention",
        "numeric_faithfulness",
        "verified",
        "tool_steps",
        "tool_calls",
        "seconds",
    )
    out: dict[str, float] = {}
    for k in keys:
        vals = [float(r[k]) for r in rows if k in r]
        if vals:
            out[k] = sum(vals) / len(vals)
    by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        cat = r.get("category") or r.get("type")
        if cat:
            by_cat[str(cat)].append(r)
    for cat, group in by_cat.items():
        vals = [float(r["correctness"]) for r in group if "correctness" in r]
        if vals:
            out[f"correctness_{cat}"] = sum(vals) / len(vals)
    return out


def make_system(name: str, scope: Sequence[str], chunks: Sequence[Any], retriever: Any):
    if name == "graph":
        return partial(
            graph.answer_question, doc_ids=list(scope), chunks=chunks, retriever=retriever
        )
    if name == "workflow_rich":
        return partial(
            qa_agent.answer_workflow_rich, doc_ids=list(scope), chunks=chunks, retriever=retriever
        )
    if name == "bounded_agent":
        return partial(
            qa_agent.answer_agent, doc_ids=list(scope), chunks=chunks, retriever=retriever
        )
    raise ValueError(f"unknown system {name!r}; choose from {SYSTEMS}")


def log_to_mlflow(params: dict[str, Any], metrics: dict[str, float], rows: list[dict]) -> str:
    import mlflow

    default = f"sqlite:///{paths.ROOT / 'mlflow.db'}"
    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", default))
    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run(run_name=f"{params['dataset']} · {params['system']}") as run:
        mlflow.log_params(params | {"package_version": version("esg-intelligence-assistant")})
        mlflow.log_metrics(metrics)
        mlflow.log_dict({"questions": rows}, "answers.json")
        return run.info.run_id


def run_eval(
    dataset: str,
    systems: Sequence[str] = SYSTEMS,
    no_mlflow: bool = False,
) -> dict[str, dict[str, float]]:
    from esg.indexing.index import load_chunks, load_retriever

    is_multihop = (AGENT_EVAL_DIR / f"{dataset}.yaml").exists()
    bench = load_multihop(dataset) if is_multihop else corpus_eval.load_corpus(dataset)
    chunks = load_chunks(bench.scope)
    missing = sorted(set(bench.scope) - {c.doc_id for c in chunks})
    if missing:
        raise RuntimeError(f"not indexed: {', '.join(missing)}")
    retriever = load_retriever(bench.scope)
    by_id = {c.chunk_id: c for c in chunks}
    summary: dict[str, dict[str, float]] = {}

    for sys_name in systems:
        ask = make_system(sys_name, bench.scope, chunks, retriever)
        print(f"E26 · {dataset} · {sys_name}", flush=True)
        llm.USAGE.clear()
        rows: list[dict[str, Any]] = []
        for q in bench.questions:
            ans = ask(q.question)
            if is_multihop:
                sc = score_multihop(q, ans)  # type: ignore[arg-type]
                cat = q.category  # type: ignore[attr-defined]
            else:
                route = getattr(ans, "route", None) or {}
                sc = corpus_eval.score(q, ans, by_id) | {  # type: ignore[arg-type]
                    "verified": float(bool(getattr(ans, "verified", True))),
                    "tool_steps": float(route.get("tool_steps", 1)),
                    "tool_calls": float(route.get("tool_calls", 1)),
                }
                cat = q.type  # type: ignore[attr-defined]
            row = {
                "id": q.id,
                "category": cat,
                "question": q.question,
                "answer": ans.answer,
                "route": getattr(ans, "route", None),
                "citations": list(ans.citations),
            } | sc
            print(
                f"  {q.id} {cat:14} correct {row['correctness']:.2f} · "
                f"steps {int(row['tool_steps'])} · {ans.seconds:4.1f} s",
                flush=True,
            )
            rows.append(row)
        usage = llm.usage_metrics()
        means = aggregate_rows(rows) | {
            "cost_usd": usage.get("usage_cost_usd", 0.0),
            "llm_calls": usage.get("usage_calls", 0.0),
        }
        summary[sys_name] = means
        parts = [f"correct {means['correctness']:.3f}"]
        for key in (
            "correctness_structured_db",
            "correctness_multi_hop",
            "correctness_unanswerable",
        ):
            if key in means:
                parts.append(f"{key.removeprefix('correctness_')} {means[key]:.3f}")
        parts += [
            f"verified {means.get('verified', 0):.3f}",
            f"steps {means.get('tool_steps', 0):.2f}",
            f"{means['seconds']:.1f}s/q",
            f"${means['cost_usd']:.3f}",
        ]
        print("  SUMMARY: " + " · ".join(parts), flush=True)
        if not no_mlflow:
            params = {
                "dataset": dataset,
                "system": sys_name,
                "model": graph.config()["model"],
                "n_questions": len(rows),
                "scope": ",".join(bench.scope),
            }
            log_to_mlflow(params, means, rows)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="E26: workflow vs bounded agent evaluation.")
    parser.add_argument("--dataset", nargs="+", default=["esg5_multihop", "esg5"])
    parser.add_argument("--system", nargs="+", choices=SYSTEMS, default=list(SYSTEMS))
    parser.add_argument("--no-mlflow", action="store_true")
    args = parser.parse_args(argv)
    for ds in args.dataset:
        run_eval(ds, systems=args.system, no_mlflow=args.no_mlflow)
    return 0


if __name__ == "__main__":
    sys.exit(main())
