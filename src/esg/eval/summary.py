"""E11: score report summaries (`python -m esg.eval.summary score`) and build their silver set
of targets (`python -m esg.eval.summary silver`).

A summary has no hand-made reference: a reference summary would be one reader's choice, and
the gold sets' owner is not a domain expert. Its parts are scored instead:

- numbers: the share of numbers in bullets and targets that a page they cite writes (code);
- support: the share of bullets the cited pages support, judged by a jury of three models from
  other families than the summarizer (GPT, Gemini, Claude); a bullet is supported when two of
  the three say so, and partly supported when two say at least partly;
- targets: precision and recall against a silver set of the report's targets, listed by the same
  three models each reading the whole report; a target is in the set when two of three list it;
- cost, time, and the number of topics, bullets and targets.

The silver sets are written to eval/summary/<doc_id>.yaml. Score runs are logged to MLflow
(experiment `summary`) with the summary and the jury's verdicts.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from collections import Counter
from collections.abc import Callable, Sequence
from importlib.metadata import version
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, create_model

from esg import paths
from esg.eval import gate
from esg.extraction import llm
from esg.extraction.kpi import read_elements
from esg.ner.extractors import company_name
from esg.summarization import summaries as stage

JURY = (
    "openrouter:openai/gpt-6.2-sol",
    "openrouter:google/gemini-4-hydrogen",
    "openrouter:anthropic/claude-sonnet-5.5",
)
SILVER_DIR = paths.EVAL / "summary"
EXPERIMENT = "summary"
VERDICTS = ("supported", "partly", "not_supported")
METHODS = ("map_reduce", "whole")

Ask = Callable[[str, type[BaseModel], dict[str, Any]], Any]


def jury_config(model: str) -> dict[str, Any]:
    return {"model": model, "temperature": 0, "seed": 42, "num_predict": 8000,
            "reasoning_effort": "low"}  # fmt: skip


def short(model: str) -> str:
    return model.removeprefix(llm.OPENROUTER).split("/")[-1]


# --- Matching targets -------------------------------------------------------------------------


def norm(text: str) -> str:
    return re.sub(r"[^0-9a-z%.]", "", text.casefold().replace("percent", "%"))


def level(target: dict) -> frozenset | str:
    """The numbers of the level aimed at ("at least 67%" = "67%"), else its words ("net zero")."""
    found = frozenset(stage.numbers(target["target_value"]))
    return found or norm(target["target_value"])


def deadline(target: dict) -> frozenset:
    """The numbers of the target year; "every two years" or "next year" name none."""
    return frozenset(stage.numbers(target["target_year"]))


def goal_words(goal: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9%]+", goal.casefold()) if len(w) > 2}


def same_target(a: dict, b: dict) -> bool:
    """Two listings of one target: they share a page and have the same level and deadline, or,
    when neither gives a level or deadline, mostly the same words."""
    if not set(a["pages"]) & set(b["pages"]):
        return False
    keyed = [bool(level(t) or deadline(t)) for t in (a, b)]
    if all(keyed):
        return (level(a), deadline(a)) == (level(b), deadline(b))
    if any(keyed):
        return False
    wa, wb = goal_words(a["goal"]), goal_words(b["goal"])
    return bool(wa | wb) and len(wa & wb) / len(wa | wb) >= 0.5


def match(predicted: Sequence[dict], reference: Sequence[dict]) -> list[tuple[int, int]]:
    """One-to-one pairs (predicted index, reference index), in reading order."""
    pairs, used = [], set()
    for i, p in enumerate(predicted):
        j = next((j for j, r in enumerate(reference) if j not in used and same_target(p, r)), None)
        if j is not None:
            used.add(j)
            pairs.append((i, j))
    return pairs


def agree(listings: dict[str, list[dict]], votes: int = 2) -> tuple[list[dict], list[dict]]:
    """The targets listed by at least `votes` models, and those listed by fewer. Each takes the
    wording of the first model in the jury's order that listed it, every page any listed, and
    the models that listed it."""
    clusters: list[list[tuple[str, dict]]] = []
    for model, targets in listings.items():
        for t in targets:
            home = next(
                (c for c in clusters
                 if model not in {m for m, _ in c} and any(same_target(t, x) for _, x in c)),
                None,
            )  # fmt: skip
            if home is None:
                clusters.append([(model, t)])
            else:
                home.append((model, t))
    kept, dropped = [], []
    for cluster in clusters:
        first = dict(cluster[0][1])
        first["pages"] = sorted({p for _, t in cluster for p in t["pages"]})
        first["votes"] = [short(m) for m, _ in cluster]
        (kept if len(cluster) >= votes else dropped).append(first)
    order = lambda t: (t["pages"][0], t["goal"])  # noqa: E731
    return sorted(kept, key=order), sorted(dropped, key=order)


# --- Silver set -------------------------------------------------------------------------------


def list_targets(doc_id: str, model: str, ask: Ask, settings: dict[str, Any]) -> list[dict]:
    """One juror's targets of a whole report, checked like the stage's (pages it read)."""
    pages = stage.page_texts(read_elements(doc_id))
    keys = tuple(settings["topics"])
    prompt = stage.fill(
        "targets_jury_v1.md",
        company=company_name(doc_id),
        report=stage.report_label(doc_id),
        topics=stage.topic_list(settings["topics"]),
        pages=stage.render(pages, pages),
    )
    output = create_model("Targets", targets=(list[stage.target_model(keys)], ...))
    answer = ask(prompt, output, jury_config(model))
    if answer is None:
        print(f"{short(model)}: the answer did not parse", flush=True)
        return []
    stats: Counter = Counter()
    checked = [stage.check_target(t.model_dump(), pages, set(pages), stats) for t in answer.targets]
    return [t for t in checked if t]


def silver_set(
    doc_id: str, jury: Sequence[str] = JURY, ask: Ask | None = None
) -> tuple[dict, dict[str, list[dict]]]:
    """The silver set of a report's targets, and each juror's own list."""
    ask = ask or llm.ask
    settings = stage.config()
    listings = {model: list_targets(doc_id, model, ask, settings) for model in jury}
    kept, dropped = agree(listings)
    fields = ("goal", "target_value", "base_year", "target_year", "status", "pages", "votes")
    return {
        "doc_id": doc_id,
        "jury": [short(m) for m in jury],
        "listed": {short(m): len(t) for m, t in listings.items()},
        "targets": [{k: t[k] for k in fields} for t in kept],
        "one_vote": [{k: t[k] for k in fields} for t in dropped],
    }, listings


def write_silver(silver: dict, out_dir: Path = SILVER_DIR) -> Path:
    header = (
        f"# Silver set: the targets of {silver['doc_id']}, listed by three models reading\n"
        "# the whole report (python -m esg.eval.summary silver); their own lists are in the\n"
        "# .jury.json beside it. A target is kept when two of the three list it (the same level\n"
        "# and deadline on a shared page); one_vote is not scored.\n"
        "# Nobody checked it by hand.\n"
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{silver['doc_id']}.yaml"
    body = yaml.safe_dump(silver, allow_unicode=True, sort_keys=False, width=100)
    path.write_text(header + body, encoding="utf-8")
    return path


def load_silver(doc_id: str, silver_dir: Path = SILVER_DIR) -> dict | None:
    path = silver_dir / f"{doc_id}.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else None


# --- Judging bullets --------------------------------------------------------------------------


def verdict_model(ids: tuple[str, ...]) -> type[BaseModel]:
    verdict = create_model(
        "Verdict",
        id=(Literal[ids], ...),  # type: ignore[valid-type]
        verdict=(Literal[VERDICTS], ...),  # type: ignore[valid-type]
        problem=(str, ...),
    )
    return create_model("Verdicts", verdicts=(list[verdict], ...))


def bullets(summary: dict) -> list[dict]:
    """Every bullet of a summary with its topic and kind (state or targets)."""
    return [
        b | {"topic": s["topic"], "kind": kind}
        for s in summary["topics"]
        for kind in ("state", "targets")
        for b in s[kind]
    ]


def judge(
    doc_id: str,
    summary: dict,
    pages: dict[int, str],
    jury: Sequence[str] = JURY,
    ask: Ask | None = None,
) -> list[dict]:
    """Each bullet with every juror's verdict, judged a topic at a time against its pages."""
    ask = ask or llm.ask
    out = bullets(summary)
    for b in out:
        b["verdicts"] = {}
    for topic in dict.fromkeys(b["topic"] for b in out):
        group = [b for b in out if b["topic"] == topic]
        ids = tuple(f"B{i}" for i in range(1, len(group) + 1))
        cited = sorted({p for b in group for p in b["pages"]})
        prompt = stage.fill(
            "summary_judge_v1.md",
            company=company_name(doc_id),
            bullets="\n".join(
                f"[{i}] {b['text']} (cites p. {', '.join(map(str, b['pages']))})"
                for i, b in zip(ids, group, strict=True)
            ),
            pages=stage.render(pages, cited),
        )
        for model in jury:
            answer = ask(prompt, verdict_model(ids), jury_config(model))
            for v in answer.verdicts if answer else []:
                b = group[ids.index(v.id)]
                b["verdicts"].setdefault(short(model), {"verdict": v.verdict, "problem": v.problem})
    return out


def majority(verdicts: dict[str, dict], votes: int = 2) -> str:
    """supported when `votes` jurors say so; partly when `votes` say at least partly."""
    said = Counter(v["verdict"] for v in verdicts.values())
    if said["supported"] >= votes:
        return "supported"
    if said["supported"] + said["partly"] >= votes:
        return "partly"
    return "not_supported"


# --- Scoring ----------------------------------------------------------------------------------


def score(summary: dict, judged: list[dict] | None, silver: dict | None) -> dict[str, float]:
    metrics: dict[str, float] = {
        "topics": len(summary["topics"]),
        "bullets": len(bullets(summary)),
        "targets": len(summary["targets"]),
    }
    items = bullets(summary) + summary["targets"]
    n = sum(len(stage.numbers(" ".join(str(i.get(k, "")) for k in ("text", *stage.TARGET_TEXT))))
            for i in items)  # fmt: skip
    missing = sum(len(i["unverified"]) for i in items)
    metrics["numbers_found"] = (n - missing) / n if n else 1.0
    if judged:
        final = Counter(majority(b["verdicts"]) for b in judged)
        metrics["support"] = final["supported"] / len(judged)
        metrics["at_least_partly"] = (final["supported"] + final["partly"]) / len(judged)
    if silver is not None:
        pairs = match(summary["targets"], silver["targets"])
        p = len(pairs) / len(summary["targets"]) if summary["targets"] else 0.0
        r = len(pairs) / len(silver["targets"]) if silver["targets"] else 0.0
        metrics |= {"targets_precision": p, "targets_recall": r,
                    "targets_f1": 2 * p * r / (p + r) if p + r else 0.0}  # fmt: skip
    return metrics


def log_to_mlflow(params: dict, metrics: dict, summary: dict, judged: list[dict] | None) -> None:
    import mlflow  # slow to import; only needed when a run is logged

    default = f"sqlite:///{paths.ROOT / 'mlflow.db'}"
    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", default))
    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run(run_name=f"{params['method']} · {params['model']}"):
        mlflow.log_params(params | {"package_version": version("esg-intelligence-assistant")})
        mlflow.log_metrics(metrics)
        mlflow.log_dict(summary, "summary.json")
        if judged:
            mlflow.log_dict({"bullets": judged}, "verdicts.json")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score report summaries (E11).")
    sub = parser.add_subparsers(dest="command", required=True)
    silver = sub.add_parser("silver", help="build the silver set of targets with the jury")
    silver.add_argument("--docs", nargs="+", default=["nvidia_fy2025_sr"])
    run = sub.add_parser("score", help="summarize, judge and score")
    run.add_argument("--docs", nargs="+", default=["nvidia_fy2025_sr"])
    run.add_argument("--method", nargs="+", choices=METHODS, default=list(METHODS))
    run.add_argument("--runs", type=int, default=1, help="repeats per method (API runs vary)")
    run.add_argument("--no-judge", action="store_true", help="score numbers and targets only")
    run.add_argument("--no-mlflow", action="store_true", help="print only, log no run")
    # E31: the summarizer's call settings, overriding configs/summary.yaml and params.yaml
    run.add_argument("--providers", nargs="+", help="pin OpenRouter providers, e.g. deepinfra/fp8")
    run.add_argument("--reasoning-effort", choices=("none", "low", "medium", "high"))
    run.add_argument("--parallel", type=int, help="model calls at once")
    run.add_argument(
        "--check", action="store_true", help="fail below configs/eval_thresholds.yaml (summary)"
    )
    for p in (silver, run):
        p.add_argument("--jury", nargs="+", default=list(JURY))
    args = parser.parse_args(argv)

    if args.command == "silver":
        for doc_id in args.docs:
            llm.USAGE.clear()
            result, listings = silver_set(doc_id, args.jury)
            path = write_silver(result)
            lists = path.with_suffix(".jury.json")
            lists.write_text(json.dumps(listings, indent=1, ensure_ascii=False), encoding="utf-8")
            kept, one = len(result["targets"]), len(result["one_vote"])
            print(f"{doc_id}: {kept} targets kept, {one} with one vote, listed {result['listed']}")
            print(f"-> {path}; {llm.usage_metrics()}")
        return 0

    if args.parallel:
        os.environ["ESG_LLM_PARALLEL_CALLS"] = str(args.parallel)
    pinned = {"providers": args.providers, "reasoning_effort": args.reasoning_effort}
    pinned = {key: value for key, value in pinned.items() if value}
    code = 0
    for doc_id in args.docs:
        pages = stage.page_texts(read_elements(doc_id))
        reference = load_silver(doc_id)
        for method in args.method:
            settings = stage.config() | {"method": method}
            settings["model"] = settings["model"] | pinned
            for i in range(args.runs):
                summary, meta = stage.summarize_report(doc_id, settings=settings)
                llm.USAGE.clear()
                judged = None if args.no_judge else judge(doc_id, summary, pages, args.jury)
                metrics = score(summary, judged, reference)
                metrics |= {
                    "seconds": meta["seconds"],
                    "cost_usd": meta["usage"].get("usage_cost_usd", 0.0),
                    "judge_cost_usd": llm.usage_metrics().get("usage_cost_usd", 0.0),
                }
                shown = " · ".join(f"{k} {v:.3f}" for k, v in metrics.items())
                print(f"{doc_id} · {method} · run {i + 1}: {shown}", flush=True)
                if args.check:
                    code |= gate.verdict("summary", doc_id, metrics)
                if not args.no_mlflow:
                    params = {
                        "doc_id": doc_id,
                        "method": method,
                        "model": settings["model"]["name"],
                        "prompts": ",".join(settings["prompts"].values()),
                        "run": i + 1,
                        "jury": ",".join(short(m) for m in args.jury),
                        "silver": reference is not None,
                        "providers": ",".join(pinned.get("providers", [])) or "any",
                        "reasoning_effort": pinned.get("reasoning_effort", "low"),
                        "parallel": llm.parallel_calls("summarize"),
                        "judged": judged is not None,
                    }
                    log_to_mlflow(params, metrics, summary, judged)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
