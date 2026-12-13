"""Score the answers of the QA chain on the QA gold sets (Phase 4 baseline).

Every gold question is answered by `esg.qa.answer` and scored against the gold answer, with no
LLM judge:

- correctness: a numeric question is right when the value is within 0.5 % of the gold value, or
  its key facts appear as written in the answer; running-text and two-place questions score the
  share of their key facts in the answer; an unanswerable question is right when the answer
  abstains (found false)
- false_abstention: an answerable question the answer said the report does not cover
- citation_precision: the share of cited chunks that hold evidence (a table row only with a key
  fact); citation_recall: the share of evidence groups a cited chunk holds; citation_page:
  whether a cited chunk is on an evidence page
- numeric_faithfulness: the share of the answer's numbers that appear in the passages the model
  read; a number it calculated (a percentage change) counts as not found
- context_recall: the share of evidence groups in the passages at all, so a wrong answer can be
  told apart: evidence missing (retrieval) or evidence there (generation)

Run with `make eval-qa`, or for a subset: `python -m esg.eval.answers --context retrieved full`.
Each context mode and wording is one MLflow run in the experiment `qa`. Needs Ollama and the
index stage's output.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Callable, Mapping
from functools import partial
from importlib.metadata import version
from typing import Any

from esg import paths
from esg.eval.gate import failures, limits
from esg.eval.qa import GOLD_DIR, ORIGINS, Question, load_gold
from esg.eval.retrieval import aggregate, holds
from esg.extraction import llm
from esg.extraction.llm import model_config
from esg.indexing.chunks import Chunk
from esg.qa.answer import CONTEXTS, Answer, answer_question

EXPERIMENT = "qa"
TOLERANCE = 0.005
CHANGE_TOLERANCE = 0.5  # trend questions: percentage points between the stated and the gold change
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
NUMERIC = ("numeric_metric", "numeric_table")
COLUMNS = (
    "correctness",
    "false_abstention",
    "citation_precision",
    "citation_recall",
    "numeric_faithfulness",
    "context_recall",
    "seconds",
)
LABELS = {
    "correctness": "correct",
    "false_abstention": "falseNo",
    "citation_precision": "citeP",
    "citation_recall": "citeR",
    "numeric_faithfulness": "numFaith",
    "context_recall": "ctxR",
    "seconds": "s/q",
}


def numbers_in(text: str) -> list[str]:
    return [n.rstrip(",") for n in NUMBER.findall(text)]


def supported(number: str, context: str) -> bool:
    return number in context or number.replace(",", "") in context.replace(",", "")


def covered(chunks: list[Chunk], q: Question) -> float:
    groups = q.evidence
    return sum(any(holds(c, g, q.key_facts) for c in chunks) for g in groups) / len(groups)


def score(q: Question, a: Answer, chunks: Mapping[str, Chunk]) -> dict[str, Any]:
    """The metrics of one answer to one gold question. A query graph's answer also brings its
    `sources`: the facts it read from SQLite count as evidence like chunks."""
    row: dict[str, Any] = {"seconds": float(a.seconds), "valid": a.valid, "found": a.found}
    chunks = {**chunks, **getattr(a, "sources", {})}
    text = a.answer.lower()
    facts = sum(f.lower() in text for f in q.key_facts) / len(q.key_facts) if q.key_facts else 0.0
    if q.type == "unanswerable":
        row["correctness"] = 0.0 if a.found else 1.0
        return row
    row["false_abstention"] = 0.0 if a.found else 1.0
    row["context_recall"] = covered([chunks[i] for i in a.context if i in chunks], q)
    if not a.found:
        row["correctness"] = 0.0
        return row
    if q.type == "trend":  # the start and end values, and the change in % (sign in the words)
        stated = [float(n.replace(",", "")) for n in numbers_in(a.answer)]
        stated += [a.value] if a.value is not None else []
        change = q.value is not None and any(
            abs(abs(x) - abs(q.value)) <= CHANGE_TOLERANCE for x in stated
        )
        row["correctness"] = 1.0 if change and facts == 1.0 else 0.0
    elif q.type in NUMERIC:
        close = a.value is not None and q.value is not None
        close = close and abs(a.value - q.value) <= TOLERANCE * max(abs(q.value), 1e-9)
        row["correctness"] = 1.0 if close or facts == 1.0 else 0.0
    else:
        row["correctness"] = facts
    cited = [chunks[i] for i in a.citations if i in chunks]
    hits = [any(holds(c, g, q.key_facts) for g in q.evidence) for c in cited]
    row["citation_precision"] = sum(hits) / len(cited) if cited else 0.0
    row["citation_recall"] = covered(cited, q)
    pages = {loc.page for g in q.evidence for loc in g}
    row["citation_page"] = 1.0 if any(set(c.pages) & pages for c in cited) else 0.0
    numbers = numbers_in(a.answer)
    if numbers:
        found = sum(supported(n, a.context_text) for n in numbers)
        row["numeric_faithfulness"] = found / len(numbers)
    return row


def run(
    gold, chunks: list[Chunk], retriever: Any, mode: str, wording: str, ask: Callable | None = None
) -> list[dict[str, Any]]:
    """One row per gold question: the answer and its metrics. Unanswerable questions have no
    paraphrase and are asked as written in both wordings."""
    ask = ask or answer_question
    by_id = {c.chunk_id: c for c in chunks}
    rows = []
    for q in gold.questions:
        text = q.paraphrase if wording == "paraphrase" and q.paraphrase else q.question
        a = ask(text, gold.doc_id, chunks, retriever, mode=mode)
        # the number the model put in the value field, kept as text: every float in a row is a
        # metric that `aggregate` averages, and a reported value is not one
        row = {"id": q.id, "type": q.type, "question": text, "answer": a.answer,
               "value": None if a.value is None else str(a.value),
               "value_filled": float(a.value is not None),
               "citations": list(a.citations)} | score(q, a, by_id)  # fmt: skip
        print(
            f"  {q.id} {q.type:14} correct {row['correctness']:.2f} · {a.seconds:5.1f} s",
            flush=True,
        )
        rows.append(row)
    return rows


def understood_first(ask: Callable) -> Callable:
    """`ask` on each question as the app understands it (esg.qa.understand) before answering;
    one found off topic gets the app's answer to it."""
    from esg.qa.ask import off_topic
    from esg.qa.understand import understand

    def asked(question: str, doc_id: str, chunks: Any, retriever: Any, **kwargs: Any) -> Any:
        understood = understand(question, [], [doc_id])
        if understood.kind == "off_topic":
            return off_topic(question)
        return ask(understood.question, doc_id, chunks, retriever, **kwargs)

    return asked


def log_to_mlflow(params: dict[str, Any], metrics: dict[str, float], rows: list[dict]) -> str:
    import mlflow  # slow to import; only needed when a run is logged

    default = f"sqlite:///{paths.ROOT / 'mlflow.db'}"
    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", default))
    mlflow.set_experiment(EXPERIMENT)
    name = " · ".join(str(params[k]) for k in ("context", "wording", "model"))
    if params.get("retriever", "index") != "index":
        name += f" · {params['retriever']} {params['embedding_model']}"
        if params.get("bm25_weight") is not None:
            name += f" ×{params['bm25_weight']:g}"
    with mlflow.start_run(run_name=name) as run:
        mlflow.log_params(params | {"package_version": version("esg-intelligence-assistant")})
        mlflow.log_metrics(metrics)
        mlflow.log_dict({"questions": rows}, "answers.json")
        return run.info.run_id


def main(argv: list[str] | None = None) -> int:
    from esg.indexing.index import load_chunks, load_retriever

    parser = argparse.ArgumentParser(description="Score the QA chain's answers on the gold sets.")
    parser.add_argument("--docs", nargs="+", metavar="DOC_ID", help="default: every QA gold file")
    config = model_config("qa_answer")
    parser.add_argument("--context", nargs="+", choices=CONTEXTS, default=[config["context"]])
    parser.add_argument(
        "--wording", nargs="+", choices=["question", "paraphrase"], default=["question"]
    )
    parser.add_argument("--no-mlflow", action="store_true", help="print only, log no run")
    parser.add_argument(
        "--check", action="store_true", help="fail below configs/eval_thresholds.yaml"
    )
    parser.add_argument(
        "--origin", nargs="+", choices=ORIGINS, default=list(ORIGINS),
        help="only questions of these origins (hand · kpi_gold · jury); the gate uses hand",
    )  # fmt: skip
    parser.add_argument(
        "--model", help="an Ollama model, or openrouter:<id> for an API model (E12)"
    )
    parser.add_argument(
        "--system", choices=["chain", "graph"], default="chain",
        help="the Phase 4 chain (esg.qa.answer) or the query graph (esg.qa.graph, E17)",
    )  # fmt: skip
    parser.add_argument(
        "--retriever",
        choices=["hybrid", "embedding"],
        help="build this retriever in memory instead of loading the index (E13)",
    )
    parser.add_argument("--embedding-model", help="with --retriever: the embedding model (E13)")
    parser.add_argument(
        "--bm25-weight", type=float, help="with --retriever hybrid: BM25's fusion weight (E13b)"
    )
    parser.add_argument(
        "--understand", action="store_true",
        help="understand each question first, as the app does (esg.qa.understand, E23)",
    )  # fmt: skip
    args = parser.parse_args(argv)
    if args.model:
        config["model"] = args.model
    ask = partial(answer_question, config=config)
    if args.system == "graph":
        from esg.qa import graph

        settings = graph.config() | ({"model": args.model} if args.model else {})
        ask = partial(graph.answer_question, settings=settings)
        prompts = f"{settings['router_prompt']},{settings['prompt']}"
        config = config | {"model": settings["model"], "prompt": prompts}
    if args.understand:
        ask = understood_first(ask)
        config = config | {"understand": llm.model_config("qa_understand")["prompt"]}
    problems: list[str] = []
    docs = args.docs or sorted(p.stem for p in GOLD_DIR.glob("*.yaml"))
    for doc_id in docs:
        gold = load_gold(doc_id, origins=tuple(args.origin))
        chunks = load_chunks([doc_id])
        if not chunks:
            print(f"{doc_id}: no index; run the index stage first", file=sys.stderr)
            return 1
        if args.retriever:
            from esg.indexing.retrieval import EMBEDDING_MODEL, make_retriever

            embedding_model = args.embedding_model or EMBEDDING_MODEL
            retriever = make_retriever(
                args.retriever, chunks, model=embedding_model, bm25_weight=args.bm25_weight
            )
        else:
            retriever = load_retriever([doc_id])
        for mode in args.context:
            for wording in args.wording:
                print(f"{doc_id} · {mode} · {wording}")
                llm.USAGE.clear()
                rows = run(gold, chunks, retriever, mode, wording, ask=ask)
                means = aggregate(rows)
                if args.check:
                    problems += failures(means, limits("qa", wording))
                print("  " + " · ".join(f"{LABELS[c]} {means.get(c, 0.0):.3f}" for c in COLUMNS))
                if not args.no_mlflow:
                    params = {
                        "doc_id": doc_id,
                        "gold_status": gold.status,
                        "context": mode,
                        "wording": wording,
                        "model": config["model"],
                        "prompt": config["prompt"],
                        "budget_words": config["budget_words"],
                        "retriever": args.retriever or "index",
                        "embedding_model": args.embedding_model or "index",
                        "bm25_weight": args.bm25_weight,
                        "n_questions": len(rows),
                        "origins": ",".join(args.origin),
                        "system": args.system,
                    }
                    metrics = means | {"invalid": float(sum(not r["valid"] for r in rows))}
                    metrics |= llm.usage_metrics()
                    log_to_mlflow(params, metrics, rows)
    if problems:
        print("quality gate failed: " + "; ".join(problems), file=sys.stderr)
        return 1
    if args.check:
        print("quality gate passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
