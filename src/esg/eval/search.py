"""E28: score the app's search on the retrieval sets, with and without a reranker
(`python -m esg.eval.search`).

The search is the one the app runs: `index.load_retriever` over the stored index (Voyage
embeddings in ChromaDB, BM25 rebuilt from the chunk files) for the reports a question is asked
over. A question with its own `scope` (reports25: its report; the pilot's set: the pilot) is
searched there, as on a report's page; `--across` searches every report of the set instead, so
the search must also find the right report among 25. Every reranker named with `--rerank`
reorders the same first-stage candidates (`esg.indexing.rerank`); `none` is the first stage alone.

The sets: `reports25` (eval/retrieval, every report), `esg25_text` (eval/retrieval, questions
across reports) and `qa:<doc_id>` (a report's QA gold set in eval/qa, its answerable questions).
`--wording paraphrase` asks each question in a reader's words where the set has them.

Per question (`score_ranking`): recall at 5 and 10 and within
the answering model's budget of 1,500 words, MRR@10, the share of key facts within the budget,
and the seconds of the first stage and of the reranker. Against `none`, a reranker's questions
that gained or lost evidence within the budget are counted. Each set, wording and reranker is
one MLflow run in the experiment `search`.

    uv run python -m esg.eval.search --rerank none openrouter:mongodb/rerank-3
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Sequence
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, field_validator

from esg import llm, paths
from esg.eval import gate, runs
from esg.eval.corpus import CORPUS_DIR, Place, load_corpus
from esg.eval.qa import load_gold
from esg.indexing import index, rerank
from esg.indexing.chunks import Chunk, within_budget

EXPERIMENT = "search"
RETRIEVAL_DIR = paths.EVAL / "retrieval"
BUDGET = 1500  # words the answering model reads
POOL = 50  # candidates the first stage gives, as for an answer (esg.qa.answer)
SETS = ("reports25", "esg25_text", "qa:nvidia_fy2025_sr")
SHOWN = (
    ("recall_at_5", "R@5"),
    ("recall_at_budget", "R@budget"),
    ("context_recall_at_budget", "CtxR@budget"),
    ("mrr_at_10", "MRR@10"),
)


class RetrievalQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    type: str
    question: str
    paraphrase: str = ""  # the same question in a reader's words
    scope: tuple[str, ...] = ()  # the reports it is asked over, when not the whole set's
    key_facts: tuple[str, ...] = ()
    cells: tuple[str, ...] = ()
    evidence: tuple[tuple[Place, ...], ...]

    @field_validator("evidence", mode="before")
    @classmethod
    def read_places(cls, groups: list[list[Any]]) -> list[list[Place]]:
        out = []
        for group in groups:
            places = []
            for text in group:
                if isinstance(text, Place):
                    places.append(text)
                    continue
                doc_id, page, element_id = (str(text).split(" ") + ["", ""])[:3]
                if not page.isdigit() or not element_id.startswith("#/"):
                    raise ValueError(f"{text!r} is not 'doc_id page element_id'")
                places.append(Place(doc_id=doc_id, page=int(page), element_id=element_id))
            out.append(places)
        return out


class RetrievalBenchmark(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    status: str
    scope: tuple[str, ...]
    questions: tuple[RetrievalQuestion, ...]


def load_benchmark(name: str) -> RetrievalBenchmark:
    """Load either an `eval/retrieval/<name>.yaml` set or an `eval/qa_corpus/<name>.yaml` set
    (keeping only answerable questions that carry evidence)."""
    ret_path = RETRIEVAL_DIR / f"{name}.yaml"
    if ret_path.exists():
        raw = yaml.safe_load(ret_path.read_text(encoding="utf-8"))
        return RetrievalBenchmark.model_validate(raw)
    corpus = load_corpus(name, CORPUS_DIR)
    qs = tuple(
        RetrievalQuestion(
            id=q.id,
            type=q.type,
            question=q.question,
            key_facts=q.key_facts,
            cells=q.cells,
            evidence=q.evidence,
        )
        for q in corpus.questions
        if q.evidence
    )
    return RetrievalBenchmark(
        name=corpus.name, status=corpus.status, scope=corpus.scope, questions=qs
    )


def load_set(name: str) -> RetrievalBenchmark:
    """A retrieval set by name; `qa:<doc_id>` turns a QA gold set into one."""
    if not name.startswith("qa:"):
        return load_benchmark(name)
    doc_id = name.removeprefix("qa:")
    gold = load_gold(doc_id)
    questions = tuple(
        RetrievalQuestion(
            id=q.id, type=q.type, question=q.question, paraphrase=q.paraphrase or "",
            key_facts=q.key_facts, scope=(doc_id,),
            evidence=[[Place(doc_id=doc_id, page=loc.page, element_id=loc.element_id)
                       for loc in group] for group in q.evidence],
        )
        for q in gold.questions
        if q.type != "unanswerable" and q.evidence
    )  # fmt: skip
    return RetrievalBenchmark(name=name, status=gold.status, scope=(doc_id,), questions=questions)


class Remembered:
    """A first stage that searches each question once: every reranker reads the same candidates,
    and the first stage's seconds are counted once."""

    def __init__(self, base: Any) -> None:
        self.base = base
        self.found: dict[str, list[str]] = {}
        self.took: dict[str, float] = {}  # seconds per question

    def search(self, question: str, k: int) -> list[str]:
        if question not in self.found:
            start = time.perf_counter()
            self.found[question] = self.base.search(question, POOL)
            self.took[question] = time.perf_counter() - start
        return self.found[question][:k]


def holds(chunk: Chunk, group: Sequence[Place], key_facts: Sequence[str] = ()) -> bool:
    if not any(p.doc_id == chunk.doc_id and p.element_id in chunk.element_ids for p in group):
        return False
    return chunk.row is None or not key_facts or any(f in chunk.text for f in key_facts)


def score_ranking(
    ranking: Sequence[Chunk], q: RetrievalQuestion, budget: int = BUDGET
) -> dict[str, float]:
    facts = q.cells or q.key_facts
    groups = q.evidence
    top10 = list(ranking[:10])
    out: dict[str, float] = {}
    for k in (5, 10):
        out[f"recall_at_{k}"] = sum(
            any(holds(c, g, facts) for c in top10[:k]) for g in groups
        ) / len(groups)
    relevant = [any(holds(c, g, facts) for g in groups) for c in top10]
    first = next((rank for rank, hit in enumerate(relevant, start=1) if hit), None)
    out["mrr_at_10"] = 1.0 / first if first else 0.0
    used = within_budget(ranking, budget)
    r_budget = sum(any(holds(c, g, facts) for c in used) for g in groups) / len(groups)
    out["recall_at_budget"] = r_budget
    out["full_hit_at_budget"] = 1.0 if r_budget >= 0.999 else 0.0
    out["chunks_in_budget"] = float(len(used))
    if q.key_facts:
        text = " ".join(c.text for c in used).lower()
        out["context_recall_at_budget"] = sum(f.lower() in text for f in q.key_facts) / len(
            q.key_facts
        )
    return out


def scope_of(q: RetrievalQuestion, bench: RetrievalBenchmark, across: bool) -> tuple:
    return tuple(bench.scope) if across or not q.scope else tuple(q.scope)


def run(
    bench: RetrievalBenchmark,
    rerankers: Sequence[str],
    wording: str = "question",
    across: bool = False,
    load: Any = None,
    chunks_of: Any = None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, float]]:
    """Per reranker, one row per question (its scores, seconds and top chunks), and the cost of
    its calls (the first stage's query embeddings fall to the first reranker, `none`). `load`
    and `chunks_of` give the search of a scope and the chunks it names (E29 swaps them)."""
    load = load or index.load_retriever
    chunks = {c.chunk_id: c for c in (chunks_of or index.load_chunks)(bench.scope)}
    firsts: dict[tuple, Remembered] = {}
    out: dict[str, list[dict[str, Any]]] = {}
    costs: dict[str, float] = {}
    for name in rerankers:
        reranker = rerank.make_reranker(name)
        spent = llm.USAGE["cost_usd"]
        rows = []
        for q in bench.questions:
            text = q.paraphrase if wording == "paraphrase" else q.question
            if not text:
                continue
            scope = scope_of(q, bench, across)
            if scope not in firsts:
                firsts[scope] = Remembered(load(list(scope), rerank_with="none"))
            first = firsts[scope]
            searched: Any = first
            if reranker is not None:
                own = [c for c in chunks.values() if c.doc_id in scope]
                searched = rerank.Reranked(first, reranker, own)
            ranked = [chunks[i] for i in searched.search(text, POOL) if i in chunks]
            rows.append(
                {"id": q.id, "type": q.type, "ranking": [c.chunk_id for c in ranked[:10]]}
                | score_ranking(ranked, q)
                | {
                    "first_seconds": first.took[text],
                    "rerank_seconds": searched.seconds if reranker is not None else 0.0,
                }
            )
        out[name] = rows
        costs[name] = llm.USAGE["cost_usd"] - spent
    return out, costs


def app_reranker() -> str:
    """The reranker the app uses (configs/models.yaml `retrieval_rerank`)."""
    from esg.indexing.rerank import SETTINGS

    return str(SETTINGS.get("model") or "none")


def slices(rows: Sequence[dict[str, Any]], key: str = "type") -> dict[str, str]:
    """The search by question type: "n 12 · R@budget 1.000 · MRR@10 0.917"."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(str(row.get(key, "?")), []).append(row)
    return {
        kind: f"n {len(g)} · R@budget {mean(g, 'recall_at_budget'):.3f}"
        f" · MRR@10 {mean(g, 'mrr_at_10'):.3f}"
        for kind, g in sorted(groups.items())
    }


def mean(rows: Sequence[dict[str, Any]], key: str) -> float:
    values = [float(r[key]) for r in rows if key in r]
    return sum(values) / len(values) if values else 0.0


def against(rows: Sequence[dict], base: Sequence[dict], key: str = "recall_at_budget") -> str:
    """How many questions gained and lost evidence within the budget against the base."""
    before = {r["id"]: r[key] for r in base}
    gained = sum(r[key] > before[r["id"]] for r in rows)
    lost = sum(r[key] < before[r["id"]] for r in rows)
    return f"+{gained} −{lost}"


def log_to_mlflow(
    params: dict[str, Any], metrics: dict[str, float], rows: list[dict], experiment: str
) -> str:
    keys = ("variant", "set", "wording", "reranker")
    name = " · ".join(str(params[k]) for k in keys if k in params)
    return runs.log(experiment, name, params, metrics, {"questions.json": {"questions": rows}})


HEADER = (
    f"{'set':22} {'variant':11} {'reranker':36} {'n':>4}"
    + "".join(f"{label:>12}" for _, label in SHOWN)
    + f"{'vs none':>10}{'first s':>9}{'rerank s':>9}{'cost $':>9}"
)


def report(
    bench: RetrievalBenchmark,
    results: dict[str, list[dict[str, Any]]],
    costs: dict[str, float],
    variant: str,
    args: argparse.Namespace,
    experiment: str = EXPERIMENT,
) -> None:
    """One line per reranker, each logged to MLflow unless `--no-mlflow`; their metrics."""
    out: dict[str, dict[str, float]] = {}
    for reranker, rows in results.items():
        metrics = {key: mean(rows, key) for key, _ in SHOWN} | {
            "first_seconds": mean(rows, "first_seconds"),
            "rerank_seconds": mean(rows, "rerank_seconds"),
            "chunks_in_budget": mean(rows, "chunks_in_budget"),
            "cost_usd": costs[reranker],
        }
        print(
            f"{bench.name:22} {variant:11} {reranker:36} {len(rows):4d}"
            + "".join(f"{metrics[key]:12.3f}" for key, _ in SHOWN)
            + f"{against(rows, results['none']):>10}"
            + f"{metrics['first_seconds']:9.2f}{metrics['rerank_seconds']:9.2f}"
            + f"{costs[reranker]:9.4f}",
            flush=True,
        )
        if not args.no_mlflow:
            params = {
                "variant": variant,
                "set": bench.name,
                "set_status": bench.status,
                "wording": args.wording,
                "across": args.across,
                "reranker": reranker,
                "pool": rerank.SETTINGS.get("pool", rerank.POOL),
                "per_company": rerank.SETTINGS.get("per_company", rerank.PER_COMPANY),
                "n_questions": len(rows),
            }
            log_to_mlflow(params, metrics, rows, experiment)
        out[reranker] = metrics
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score the app's search, with rerankers (E28).")
    parser.add_argument("--set", nargs="+", default=list(SETS), dest="sets")
    parser.add_argument(
        "--rerank", nargs="+", default=["none"],
        help="none, app (the one configs/models.yaml names), openrouter:<id>, ...",
    )  # fmt: skip
    parser.add_argument("--wording", choices=["question", "paraphrase"], default="question")
    parser.add_argument("--across", action="store_true", help="search every report of the set")
    parser.add_argument("--no-mlflow", action="store_true")
    parser.add_argument(
        "--check", action="store_true",
        help="fail below configs/eval_thresholds.yaml (search) for the last reranker",
    )  # fmt: skip
    args = parser.parse_args(argv)
    named = [app_reranker() if r == "app" else r for r in args.rerank]
    rerankers = list(dict.fromkeys(["none", *named]))
    print(HEADER)
    code = 0
    for name in args.sets:
        bench = load_set(name)
        results, costs = run(bench, rerankers, args.wording, args.across)
        metrics = report(bench, results, costs, "app", args)
        if args.check:
            checked = rerankers[-1]
            for kind, shown in slices(results[checked]).items():
                print(f"  {kind:24} {shown}")
            key = f"{bench.name}_{'across' if args.across else 'own'}"
            code |= gate.verdict("search", key, metrics[checked])
    return code


if __name__ == "__main__":
    sys.exit(main())
