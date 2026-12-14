"""E19: semantic QA quality evaluation with a three-model jury (`python -m esg.eval.qa_quality`).

Deterministic QA metrics (`esg.eval.answers`, `esg.eval.corpus`) verify key facts, numeric
tolerance, citations, and printed numbers, but cannot detect unsupported qualitative claims or
answers that miss part of the question. This module scores each answer with a jury of three model
families (`GPT-6.2 Sol`, `Gemini 4 Hydrogen`, `Claude Sonnet 5.5`; 2-of-3 majority):

- claim_faithfulness: median across jurors of (supported atomic claims / total atomic claims);
- answer_faithful / at_least_partly: 2-of-3 majority verdict on faithfulness;
- answer_relevancy / relevant_rate: 2-of-3 majority verdict on relevancy (1.0 / 0.5 / 0.0);
- leave-self-out averages when the evaluated answer model belongs to one of the jury families, so
  potential self-preference is reported transparently.

Supports both the single-report pilot gold set (`--dataset pilot`) and cross-report corpus sets
(`--dataset esg5`), across `chain` or `graph` and any model (`--model`), logging full claim-level
verdicts to MLflow (experiment `qa_quality`).
"""

from __future__ import annotations

import argparse
import os
import statistics
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from importlib.metadata import version
from typing import Any, Literal

from pydantic import BaseModel

from esg import paths
from esg.eval import answers as pilot_eval
from esg.eval import corpus as corpus_eval
from esg.eval.qa import ORIGINS, load_gold
from esg.eval.summary import JURY, jury_config, majority, short
from esg.extraction import llm

EXPERIMENT = "qa_quality"
PROMPT = "qa_judge_v1.md"
FAITH_LEVELS = ("supported", "partly", "not_supported")
REL_LEVELS = ("relevant", "partial", "irrelevant")
REL_SCORE = {"relevant": 1.0, "partial": 0.5, "irrelevant": 0.0}
MAX_CONTEXT_CHARS = 24000

Ask = Callable[[str, type[BaseModel], dict[str, Any]], Any]


class ClaimVerdict(BaseModel):
    claim: str
    verdict: Literal["supported", "not_supported"]
    reason: str = ""


class QAJudgment(BaseModel):
    claims: list[ClaimVerdict]
    faithfulness: Literal["supported", "partly", "not_supported"]
    relevancy: Literal["relevant", "partial", "irrelevant"]
    problem: str = ""


def model_settings(base: dict[str, Any], model: str | None) -> dict[str, Any]:
    """Copy a role's config, overriding `model` and clearing Qwen-specific routing when another
    model family is requested (so OpenRouter does not reject GPT/Claude calls for fp8/DeepInfra)."""
    out = dict(base)
    if not model or model == base.get("model"):
        return out
    out["model"] = model
    out.pop("quantizations", None)
    out.pop("providers", None)
    if out.get("reasoning_effort") == "none":
        out["reasoning_effort"] = "low"
    return out


def judge_context(scope: Sequence[str], system: str, context_text: str) -> str:
    """Prepend the exact report-period header that `esg.qa.answer` / `esg.qa.graph` gave the
    answering model, so jurors do not flag report-level fiscal years or periods as unsupported."""
    if system == "graph":
        from esg.qa.graph import report_lines

        header = report_lines(scope)
    elif len(scope) == 1:
        from esg.qa.answer import report_line

        header = report_line(scope[0])
    else:
        from esg.qa.answer import report_name, report_period

        header = "\n".join(f"- {report_name(d)}: {report_period(d)}" for d in scope)
    return f"### Reports in scope\n{header}\n\n{context_text.strip()}"


def build_prompt(question: str, answer: str, found: bool, context_text: str) -> str:
    text = (llm.PROMPTS / PROMPT).read_text(encoding="utf-8")
    context = context_text.strip()
    if len(context) > MAX_CONTEXT_CHARS:
        context = context[:MAX_CONTEXT_CHARS] + "\n... [truncated]"
    fills = {
        "question": question,
        "found": "true" if found else "false",
        "answer": answer.strip() or "(empty)",
        "context": context or "(none)",
    }
    for key, value in fills.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def claim_ratio(judgment: dict[str, Any]) -> float:
    """Share of atomic claims marked supported by one juror."""
    claims = judgment.get("claims") or []
    if not claims:
        return 1.0 if judgment.get("faithfulness") == "supported" else 0.0
    return sum(c["verdict"] == "supported" for c in claims) / len(claims)


def relevancy_majority(verdicts: Mapping[str, Mapping[str, Any]], votes: int = 2) -> str:
    """`relevant` when `votes` jurors say so; `partial` when `votes` say at least partial."""
    said = Counter(v["relevancy"] for v in verdicts.values())
    if said["relevant"] >= votes:
        return "relevant"
    if said["relevant"] + said["partial"] >= votes:
        return "partial"
    return "irrelevant"


def summarize_verdicts(
    verdicts: Mapping[str, Mapping[str, Any]], exclude: str | None = None
) -> dict[str, Any]:
    """Aggregate per-juror verdicts for one answer (2-of-3 majority, or 2-of-2 when `exclude`
    drops the answerer's own model family for leave-self-out reporting)."""
    used = {k: v for k, v in verdicts.items() if k != exclude}
    if not used:
        return {}
    needed = 2 if len(used) >= 2 else 1
    faith_map = {k: {"verdict": v["faithfulness"]} for k, v in used.items()}
    faith = majority(faith_map, votes=needed)
    rel = relevancy_majority(used, votes=needed)
    ratios = [claim_ratio(v) for v in used.values()]
    unanimous_faith = len({v["faithfulness"] for v in used.values()}) == 1
    unanimous_rel = len({v["relevancy"] for v in used.values()}) == 1
    return {
        "claim_faithfulness": float(statistics.median(ratios)),
        "faithfulness_verdict": faith,
        "answer_faithful": 1.0 if faith == "supported" else 0.0,
        "at_least_partly": 1.0 if faith in ("supported", "partly") else 0.0,
        "relevancy_verdict": rel,
        "answer_relevancy": REL_SCORE[rel],
        "relevant_rate": 1.0 if rel == "relevant" else 0.0,
        "unanimous_faith": 1.0 if unanimous_faith else 0.0,
        "unanimous_rel": 1.0 if unanimous_rel else 0.0,
    }


def judge_items(
    items: Sequence[dict[str, Any]],
    jury: Sequence[str] = JURY,
    ask: Ask | None = None,
    workers: int = 6,
) -> dict[str, dict[str, dict[str, Any]]]:
    """Judge every item in `items` (id, question, answer, found, context_text) with every juror."""
    ask_fn = ask or llm.ask
    tasks = [(item, model) for item in items for model in jury]

    def one(task: tuple[dict[str, Any], str]) -> tuple[str, str, dict[str, Any] | None]:
        item, model = task
        prompt = build_prompt(
            item["question"], item["answer"], bool(item["found"]), item["context_text"]
        )
        cfg = jury_config(model) | {"num_predict": 2048}
        reply = ask_fn(prompt, QAJudgment, cfg)
        return item["id"], short(model), reply.model_dump() if reply is not None else None

    results = llm.in_parallel(one, tasks, workers=workers)
    out: dict[str, dict[str, dict[str, Any]]] = {item["id"]: {} for item in items}
    for qid, juror_name, payload in results:
        if payload is not None:
            out[qid][juror_name] = payload
    return out


def aggregate_quality(
    rows: Sequence[dict[str, Any]], self_juror: str | None = None
) -> dict[str, float]:
    """Average deterministic and jury metrics across all evaluated questions."""
    det_keys = (
        "correctness",
        "false_abstention",
        "citation_precision",
        "citation_recall",
        "numeric_faithfulness",
        "context_recall",
        "seconds",
    )
    jury_keys = (
        "claim_faithfulness",
        "answer_faithful",
        "at_least_partly",
        "answer_relevancy",
        "relevant_rate",
        "unanimous_faith",
        "unanimous_rel",
    )
    means: dict[str, float] = {}
    for key in (*det_keys, *jury_keys):
        vals = [float(r[key]) for r in rows if key in r and r[key] is not None]
        if vals:
            means[key] = sum(vals) / len(vals)
    if self_juror:
        for key in ("claim_faithfulness", "answer_faithful", "answer_relevancy"):
            no_self = [r["no_self"][key] for r in rows if r.get("no_self") and key in r["no_self"]]
            if no_self:
                means[f"{key}_no_self"] = sum(no_self) / len(no_self)
    return means


def make_asker(
    system: str,
    scope: Sequence[str],
    chunks: Sequence[Any],
    retriever: Any,
    model: str | None = None,
) -> tuple[Callable[[str], Any], dict[str, Any], str]:
    """Build a single-argument question answerer for `chain` or `graph` with optional `--model`."""
    if system == "graph":
        from esg.qa import graph

        settings = model_settings(graph.config(), model)
        ask = partial(
            graph.answer_question,
            doc_ids=list(scope),
            chunks=chunks,
            retriever=retriever,
            settings=settings,
        )
        prompts = f"{settings['router_prompt']},{settings['prompt']}"
        return ask, settings, prompts
    from esg.qa.answer import answer_question

    settings = model_settings(llm.model_config("qa_answer"), model)
    target: str | list[str] = scope[0] if len(scope) == 1 else list(scope)
    ask = partial(
        answer_question,
        doc_id=target,
        chunks=chunks,
        retriever=retriever,
        mode=settings["context"],
        config=settings,
    )
    prompt_name = settings["prompt"] if len(scope) == 1 else settings["corpus_prompt"]
    return ask, settings, prompt_name


def log_to_mlflow(params: dict[str, Any], metrics: dict[str, float], rows: list[dict]) -> str:
    import mlflow

    default = f"sqlite:///{paths.ROOT / 'mlflow.db'}"
    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", default))
    mlflow.set_experiment(EXPERIMENT)
    name = f"{params['dataset']} · {params['system']} · {short(params['model'])}"
    with mlflow.start_run(run_name=name) as run:
        mlflow.log_params(params | {"package_version": version("esg-intelligence-assistant")})
        mlflow.log_metrics(metrics)
        mlflow.log_dict({"questions": rows}, "quality.json")
        return run.info.run_id


def evaluate(
    dataset: str,
    system: str,
    model: str | None = None,
    origins: Sequence[str] = ("hand",),
    wording: str = "question",
    jury: Sequence[str] = JURY,
    workers: int = 6,
    no_judge: bool = False,
) -> tuple[dict[str, Any], dict[str, float], list[dict[str, Any]]]:
    """Run `system` + `model` on `dataset` (`pilot` or a corpus set name) and score with jury."""
    from esg.indexing.index import load_chunks, load_retriever

    if dataset == "pilot":
        doc_id = "nvidia_fy2025_sr"
        gold = load_gold(doc_id, origins=tuple(origins))
        scope: list[str] = [doc_id]
        questions = list(gold.questions)
        det_score = pilot_eval.score
    else:
        gold = corpus_eval.load_corpus(dataset)
        scope = list(gold.scope)
        questions = list(gold.questions)
        det_score = corpus_eval.score

    chunks = load_chunks(scope)
    missing = sorted(set(scope) - {c.doc_id for c in chunks})
    if missing:
        raise RuntimeError(f"not indexed: {', '.join(missing)}; run `make pipeline` first")
    retriever = load_retriever(scope)
    by_id = {c.chunk_id: c for c in chunks}
    ask, settings, prompts = make_asker(system, scope, chunks, retriever, model)
    actual_model = settings["model"]

    llm.USAGE.clear()
    rows: list[dict[str, Any]] = []
    for q in questions:
        text = q.paraphrase if wording == "paraphrase" and q.paraphrase else q.question
        ans = ask(text)
        det = det_score(q, ans, by_id)
        row = {
            "id": q.id,
            "type": q.type,
            "question": text,
            "answer": ans.answer,
            "found": ans.found,
            "citations": list(ans.citations),
            "context_text": judge_context(scope, system, ans.context_text),
            "route": getattr(ans, "route", None),
            "verified": getattr(ans, "verified", None),
        } | det
        print(
            f"  {q.id} {q.type:14} correct {row['correctness']:.2f} · {ans.seconds:4.1f} s",
            flush=True,
        )
        rows.append(row)
    answer_usage = llm.usage_metrics()

    self_juror = short(actual_model) if actual_model in jury else None
    judge_usage: dict[str, float] = {}
    if not no_judge:
        llm.USAGE.clear()
        verdicts_by_id = judge_items(rows, jury=jury, workers=workers)
        judge_usage = llm.usage_metrics()
        for row in rows:
            verdicts = verdicts_by_id.get(row["id"], {})
            row["verdicts"] = verdicts
            row |= summarize_verdicts(verdicts)
            if self_juror:
                row["no_self"] = summarize_verdicts(verdicts, exclude=self_juror)

    # Drop verbose context_text before logging to MLflow (kept lean)
    logged_rows = [{k: v for k, v in r.items() if k != "context_text"} for r in rows]
    means = aggregate_quality(logged_rows, self_juror=self_juror)
    means |= {
        "answer_cost_usd": answer_usage.get("usage_cost_usd", 0.0),
        "answer_calls": answer_usage.get("usage_calls", 0.0),
        "judge_cost_usd": judge_usage.get("usage_cost_usd", 0.0),
        "judge_calls": judge_usage.get("usage_calls", 0.0),
    }
    params = {
        "dataset": dataset,
        "system": system,
        "model": actual_model,
        "prompt": prompts,
        "judge_prompt": PROMPT,
        "wording": wording,
        "origins": ",".join(origins) if dataset == "pilot" else "corpus",
        "n_questions": len(rows),
        "jury": ",".join(short(m) for m in jury),
        "self_juror": self_juror or "none",
    }
    return params, means, logged_rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="E19: semantic QA quality evaluation with jury.")
    parser.add_argument(
        "--dataset", default="pilot", help="'pilot' (nvidia_fy2025_sr) or corpus set (e.g. esg5)"
    )
    parser.add_argument("--system", choices=["chain", "graph"], default="chain")
    parser.add_argument(
        "--model", help="override answer model (e.g. openrouter:openai/gpt-6.2-sol)"
    )
    parser.add_argument("--origin", nargs="+", choices=ORIGINS, default=["hand"])
    parser.add_argument("--wording", choices=["question", "paraphrase"], default="question")
    parser.add_argument("--jury", nargs="+", default=list(JURY))
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--no-judge", action="store_true")
    parser.add_argument("--no-mlflow", action="store_true")
    args = parser.parse_args(argv)

    print(f"E19 · {args.dataset} · {args.system} · {args.model or 'default'}", flush=True)
    params, metrics, rows = evaluate(
        dataset=args.dataset,
        system=args.system,
        model=args.model,
        origins=args.origin,
        wording=args.wording,
        jury=args.jury,
        workers=args.workers,
        no_judge=args.no_judge,
    )
    summary_keys = (
        "correctness",
        "claim_faithfulness",
        "answer_faithful",
        "answer_relevancy",
        "relevant_rate",
        "numeric_faithfulness",
        "citation_recall",
        "seconds",
        "answer_cost_usd",
        "judge_cost_usd",
    )
    shown = " · ".join(f"{k} {metrics[k]:.3f}" for k in summary_keys if k in metrics)
    print(f"SUMMARY: {shown}", flush=True)
    if params["self_juror"] != "none":
        no_self = " · ".join(
            f"{k} {metrics[k]:.3f}"
            for k in (
                "claim_faithfulness_no_self",
                "answer_faithful_no_self",
                "answer_relevancy_no_self",
            )
            if k in metrics
        )
        print(f"LEAVE-SELF-OUT ({params['self_juror']}): {no_self}", flush=True)
    if not args.no_mlflow:
        run_id = log_to_mlflow(params, metrics, rows)
        print(f"MLflow run {run_id} (experiment {EXPERIMENT})", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
