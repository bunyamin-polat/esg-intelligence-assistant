"""Score chunkings and retrievers on the QA gold sets (experiments E5 and E6).

For every answerable gold question the retriever ranks the report's chunks. A chunk holds an
evidence location when it contains that element. Per question:

- recall@k: the share of the question's evidence groups held by the top k chunks (a two-hop
  question needs both groups; any location within a group is enough)
- MRR@10: 1 / the rank of the first chunk that holds evidence, 0 beyond rank 10
- nDCG@10: binary relevance (the chunk holds evidence), against the ideal ranking
- context precision@5 (as in RAGAS, with the gold evidence deciding relevance): the mean of
  precision@i over the ranks i of the relevant chunks in the top 5; high when relevant chunks
  come first and few irrelevant ones sit between them
- context recall@k (as in RAGAS, with the gold key facts instead of an LLM judge): the share of
  the question's key facts ("12,952", "FY30") that appear in the text of the top k chunks
- recall@budget: recall within the top chunks that fit BUDGET words, the text the answering LLM
  reads. Chunkings differ in size (an element chunk has about 50 words, a fixed one 380), so
  recall@k alone favours large chunks; the budget compares them on the same amount of text

The means over questions are reported overall and per question type. Unanswerable questions have
no evidence and are scored with the answers, not here.

Run with `make eval-retrieval`, or for a subset:
`python -m esg.eval.retrieval --chunking element --retriever bm25 hybrid`. Every chunking,
retriever and embedding model is one MLflow run in the experiment `retrieval`. The embedding and
hybrid retrievers need Ollama with the embedding models.
"""

from __future__ import annotations

import argparse
import itertools
import math
import os
import sys
import time
from collections import defaultdict
from collections.abc import Sequence
from importlib.metadata import version
from typing import Any

from esg import paths, viewer
from esg.eval.gate import failures, limits
from esg.eval.qa import GOLD_DIR, ORIGINS, QAGold, Question, load_gold
from esg.extraction.llm import pdf_of
from esg.indexing.chunks import STRATEGIES, TABLES, Chunk, chunk_elements, within_budget
from esg.indexing.retrieval import (
    BM25_WEIGHT,
    EMBEDDING_MODEL,
    RETRIEVERS,
    BM25Retriever,
    EmbeddingRetriever,
    HybridRetriever,
    KeywordRetriever,
    make_retriever,
    prompts_of,
)

EXPERIMENT = "retrieval"
DEPTH = 10
POOL = 50  # chunks ranked per question: enough to fill the budget with the smallest chunks
BUDGET = 1500  # words, about 2,000 tokens
KS = (1, 3, 5, 10)
# The chosen model by default. The experiments also scored qwen3-embedding (8b, 4b, 0.6b),
# bge-m3 and nomic-embed-text: pull them and pass --embedding-model to run them again.
EMBEDDING_MODELS = (EMBEDDING_MODEL,)
COLUMNS = (
    "recall_at_5",
    "mrr_at_10",
    "context_precision_at_5",
    "context_recall_at_5",
    "recall_at_budget",
    "context_recall_at_budget",
)
LABELS = {
    "recall_at_5": "R@5",
    "mrr_at_10": "MRR@10",
    "context_precision_at_5": "CtxP@5",
    "context_recall_at_5": "CtxR@5",
    "recall_at_budget": "R@budget",
    "context_recall_at_budget": "CtxR@budget",
}


def holds(chunk: Chunk, group: Sequence[Any], key_facts: Sequence[str] = ()) -> bool:
    """Whether a chunk holds one location of an evidence group. A row chunk holds its table
    only when it also holds a key fact: the right table's wrong row does not answer."""
    if not any(loc.element_id in chunk.element_ids for loc in group):
        return False
    return chunk.row is None or not key_facts or any(f in chunk.text for f in key_facts)


def question_scores(
    ranking: Sequence[Chunk], q: Question, chunks: Sequence[Chunk], budget: int = BUDGET
) -> dict:
    top = list(ranking[:DEPTH])
    groups = q.evidence
    scores = {
        f"recall_at_{k}": sum(any(holds(c, g, q.key_facts) for c in top[:k]) for g in groups)
        / len(groups)
        for k in KS
    }
    relevant = [any(holds(c, g, q.key_facts) for g in groups) for c in top]
    first = next((rank for rank, hit in enumerate(relevant, start=1) if hit), None)
    scores["mrr_at_10"] = 1 / first if first else 0.0
    dcg = sum(1 / math.log2(rank + 1) for rank, hit in enumerate(relevant, start=1) if hit)
    n_ideal = min(DEPTH, sum(any(holds(c, g, q.key_facts) for g in groups) for c in chunks))
    ideal = sum(1 / math.log2(rank + 1) for rank in range(1, n_ideal + 1))
    scores["ndcg_at_10"] = dcg / ideal if ideal else 0.0
    found, precision = 0, 0.0
    for rank, hit in enumerate(relevant[:5], start=1):
        if hit:
            found += 1
            precision += found / rank
    scores["context_precision_at_5"] = precision / found if found else 0.0
    used = within_budget(ranking, budget)
    scores["recall_at_budget"] = sum(
        any(holds(c, g, q.key_facts) for c in used) for g in groups
    ) / len(groups)
    scores["chunks_in_budget"] = float(len(used))
    if q.key_facts:
        for name, context in (("1", top[:1]), ("5", top[:5]), ("budget", used)):
            text = " ".join(c.text for c in context)
            share = sum(fact in text for fact in q.key_facts) / len(q.key_facts)
            scores[f"context_recall_at_{name}"] = share
    return scores


def run(
    gold: QAGold, chunks: Sequence[Chunk], retriever: Any, wording: str = "question"
) -> list[dict]:
    """One row per answerable question: its scores and the ids of the top chunks. With
    `wording="paraphrase"` the paraphrase is asked instead (questions without one are left out)."""
    if isinstance(retriever, str):
        retriever = make_retriever(retriever, chunks)
    by_id = {c.chunk_id: c for c in chunks}
    rows = []
    for q in gold.questions:
        text = q.paraphrase if wording == "paraphrase" else q.question
        if q.type == "unanswerable" or not text:
            continue
        ranking = [by_id[i] for i in retriever.search(text, POOL)]
        rows.append(
            {"id": q.id, "type": q.type, "ranking": [c.chunk_id for c in ranking[:DEPTH]]}
            | question_scores(ranking, q, chunks)
        )
    return rows


def aggregate(rows: Sequence[dict]) -> dict[str, float]:
    """Mean of every metric over the questions, overall and per question type."""

    def mean(group: Sequence[dict], metric: str) -> float | None:
        values = [r[metric] for r in group if isinstance(r.get(metric), float)]
        return sum(values) / len(values) if values else None

    metrics = list(dict.fromkeys(m for r in rows for m in r if isinstance(r[m], float)))
    by_type: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_type[r["type"]].append(r)
    means = {}
    for m in metrics:
        for name, group in [(m, rows)] + [(f"{m}_{kind}", g) for kind, g in by_type.items()]:
            value = mean(group, m)
            if value is not None:
                means[name] = value
    return means


def retrievers(
    chunks: Sequence[Chunk],
    names: Sequence[str],
    models: Sequence[str],
    bm25_weights: Sequence[float] = (1.0,),
):
    """(name, embedding model, retriever, seconds to build) for every requested combination.
    The chunks are embedded once per model and shared by the embedding and hybrid retrievers;
    a hybrid is built for each BM25 weight (E13b)."""
    start = time.perf_counter()
    bm25 = BM25Retriever(chunks)
    bm25_seconds = time.perf_counter() - start
    if "keyword" in names:
        yield "keyword", None, KeywordRetriever(chunks), 0.0
    if "bm25" in names:
        yield "bm25", None, bm25, bm25_seconds
    if not {"embedding", "hybrid"} & set(names):
        return
    for model in models:
        start = time.perf_counter()
        embedding = EmbeddingRetriever(chunks, model=model)
        seconds = time.perf_counter() - start
        if "embedding" in names:
            yield "embedding", model, embedding, seconds
        if "hybrid" in names:
            for w in bm25_weights:
                name = "hybrid" if w == 1.0 else f"hybrid×{w:g}"
                yield name, model, HybridRetriever(bm25, embedding, w), seconds + bm25_seconds


def log_to_mlflow(params: dict[str, Any], metrics: dict[str, float], rows: list[dict]) -> str:
    import mlflow  # slow to import; only needed when a run is logged

    default = f"sqlite:///{paths.ROOT / 'mlflow.db'}"
    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", default))
    mlflow.set_experiment(EXPERIMENT)
    keys = ("retriever", "embedding_model", "chunking", "tables", "wording")
    name = " · ".join(str(params[k]) for k in keys)
    with mlflow.start_run(run_name=name) as run:
        mlflow.log_params(params | {"package_version": version("esg-intelligence-assistant")})
        mlflow.log_metrics(metrics)
        mlflow.log_dict({"questions": rows}, "questions.json")
        return run.info.run_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score chunkings and retrievers (E5, E6).")
    parser.add_argument("--docs", nargs="+", metavar="DOC_ID", help="default: every QA gold file")
    parser.add_argument("--chunking", nargs="+", choices=STRATEGIES, default=list(STRATEGIES))
    parser.add_argument("--retriever", nargs="+", choices=RETRIEVERS, default=list(RETRIEVERS))
    parser.add_argument(
        "--tables", nargs="+", choices=TABLES, default=["markdown"], help="how tables are written"
    )
    parser.add_argument("--embedding-model", nargs="+", default=list(EMBEDDING_MODELS))
    parser.add_argument(
        "--bm25-weight",
        nargs="+",
        type=float,
        default=[BM25_WEIGHT],
        help="hybrid: BM25's weight in the fusion, the embeddings' is 1 (E13b)",
    )
    parser.add_argument(
        "--wording",
        choices=["question", "paraphrase"],
        default="question",
        help="ask the gold questions as written, or their paraphrases in a user's words",
    )
    parser.add_argument("--no-mlflow", action="store_true", help="print only, log no run")
    parser.add_argument(
        "--check", action="store_true", help="fail below configs/eval_thresholds.yaml"
    )
    parser.add_argument(
        "--origin", nargs="+", choices=ORIGINS, default=list(ORIGINS),
        help="only questions of these origins (hand · kpi_gold · jury); the gate uses hand",
    )  # fmt: skip
    args = parser.parse_args(argv)
    problems: list[str] = []
    docs = args.docs or sorted(p.stem for p in GOLD_DIR.glob("*.yaml"))
    print(f"{'doc':18} {'chunking':8} {'tables':9} {'retriever':9} {'embedding model':19}"
          + "".join(f"{LABELS[c]:>12}" for c in COLUMNS) + "   build s")  # fmt: skip
    for doc_id in docs:
        gold = load_gold(doc_id, origins=tuple(args.origin))
        elements, _ = viewer.read_clean(doc_id)
        if not elements:
            print(f"{doc_id}: no clean output; run the pipeline first", file=sys.stderr)
            return 1
        pdf_path = pdf_of(doc_id)
        # fixed windows cut the text as written, whatever the table form: one run is enough
        combos = [(s, t) for s, t in itertools.product(args.chunking, args.tables) if s != "fixed"]
        combos += [("fixed", "-")] if "fixed" in args.chunking else []
        for strategy, tables in combos:
            form = "markdown" if tables == "-" else tables
            chunks = chunk_elements(elements, strategy, tables=form, pdf_path=pdf_path)
            for name, model, retriever, seconds in retrievers(
                chunks, args.retriever, args.embedding_model, args.bm25_weight
            ):
                rows = run(gold, chunks, retriever, args.wording)
                means = aggregate(rows)
                if args.check:
                    problems += failures(means, limits("retrieval", args.wording))
                print(
                    f"{doc_id:18} {strategy:8} {tables:9} {name:9} {model or '-':19}"
                    + "".join(f"{means[c]:12.3f}" for c in COLUMNS)
                    + f"{seconds:10.1f}"
                )
                if not args.no_mlflow:
                    params = {
                        "doc_id": doc_id,
                        "gold_status": gold.status,
                        "chunking": strategy,
                        "tables": tables,
                        "wording": args.wording,
                        "retriever": name,
                        "bm25_weight": getattr(retriever, "weights", (None,))[0],
                        "embedding_model": model or "-",
                        "query_prompt": prompts_of(model)[0] if model else "-",
                        "n_chunks": len(chunks),
                        "n_questions": len(rows),
                        "origins": ",".join(args.origin),
                    }
                    log_to_mlflow(params, means | {"build_seconds": seconds}, rows)
    if problems:
        print("quality gate failed: " + "; ".join(problems), file=sys.stderr)
        return 1
    if args.check:
        print("quality gate passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
