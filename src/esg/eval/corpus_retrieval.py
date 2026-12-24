"""E25: multi-report retrieval and reranker ablation (`python -m esg.eval.corpus_retrieval`).

Evaluates retrieval at 5-report (`esg5`) and 25-report (`esg25_text`, ~9,350 chunks) scale across
orthogonal strategies:

- `hybrid`: production baseline (Voyage-4-large + BM25 × 0.1 RRF, global top-50 -> budget).
- `header_bm25`: prepend `[Company FY<year> <year>]` to chunk text in BM25 (zero re-embedding).
- `stratified`: company-balanced retrieval (per-company Chroma + BM25 using one query embedding)
  with round-robin budget filling across mentioned companies (or all companies in scope).
- `stratified_header`: `stratified` + company/year BM25 header.
- `stratified_year`: `stratified_header` + per-(company, year) stratification when the question
  names specific report years present in scope.
- `rerank`: `hybrid` top-24 -> API listwise reranker (`prompts/rerank_v1.md`, Qwen3.8 27B
  DeepInfra, thinking off) -> budget.
- `stratified_rerank`: `stratified_year` top-24 balanced pool -> listwise reranker -> budget.
- `header_embed` (optional `--with-header-embed`): re-embed chunks with `[Company FY<year>]`
  prefix in an in-memory Chroma collection to isolate embedding-level header gain.

Logs every strategy to MLflow (experiment `retrieval_corpus`).
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable, Sequence
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, field_validator

from esg import llm, paths
from esg.eval import runs
from esg.eval.corpus import CORPUS_DIR, Place, load_corpus
from esg.indexing import index as idx_mod
from esg.indexing import retrieval as ret_mod
from esg.indexing.chunks import Chunk, within_budget
from esg.indexing.retrieval import (
    doc_metadata,
    prefix_chunks,
)
from esg.ingestion.manifest import display_name

RETRIEVAL_DIR = paths.EVAL / "retrieval"
EXPERIMENT = "retrieval_corpus"
PROMPT = "rerank_v1.md"
BUDGET = 1500
POOL = 50
RERANK_POOL = 24
SNIPPET_WORDS = 95
HEADER_BM25_WEIGHT = 0.25  # as measured in E25, whatever configs/models.yaml says today

STRATEGIES = (
    "hybrid",
    "header_bm25",
    "stratified",
    "stratified_header",
    "stratified_year",
    "rerank",
    "stratified_rerank",
)
FIRST_STAGE = {"rerank": "hybrid", "stratified_rerank": "stratified_year"}  # then the LLM reranks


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


class RerankOutput(BaseModel):
    ranked: list[int]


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


# --- Cached embedding & reranker helpers ------------------------------------------------------


class CachedEmbedder:
    """Calls the query embedding model at most once per unique question across all strategies."""

    def __init__(self, embed_fn: Callable[[list[str]], list[list[float]]]) -> None:
        self.embed_fn = embed_fn
        self.cache: dict[str, list[float]] = {}

    def vector(self, question: str) -> list[float]:
        if question not in self.cache:
            self.cache[question] = self.embed_fn([question])[0]
        return self.cache[question]


def rerank_candidates(
    question: str,
    candidates: Sequence[Chunk],
    meta: dict[str, tuple[str, int | None]],
    ask: Callable | None = None,
    config: dict[str, Any] | None = None,
) -> list[Chunk]:
    """Reorder `candidates` with one listwise Qwen3.8 27B (DeepInfra, thinking off) call."""
    if len(candidates) <= 1:
        return list(candidates)
    ask_fn = ask or llm.ask
    cfg = config or (
        llm.model_config("kpi_mapper")
        | {"num_predict": 256, "temperature": 0, "seed": 42, "reasoning_effort": "none"}
    )
    lines = []
    for i, c in enumerate(candidates, start=1):
        company, fy = meta.get(c.doc_id, (c.doc_id.split("_")[0], None))
        tag = f"{display_name(company)} FY{fy}" if fy else display_name(company)
        pages = ",".join(map(str, c.pages))
        words = c.text.split()
        snippet = " ".join(words[:SNIPPET_WORDS]) + ("..." if len(words) > SNIPPET_WORDS else "")
        lines.append(f"[{i}] ({tag}, p. {pages}) {snippet}")
    prompt = llm.fill(PROMPT, question=question, candidates="\n".join(lines))
    reply = ask_fn(prompt, RerankOutput, cfg)
    if reply is None or not reply.ranked:
        return list(candidates)
    order: list[int] = []
    seen: set[int] = set()
    for num in reply.ranked:
        if 1 <= num <= len(candidates) and num not in seen:
            seen.add(num)
            order.append(num - 1)
    # Keep any omitted candidates after the ranked ones so budget filling never starves
    order.extend(i for i in range(len(candidates)) if i not in {n - 1 for n in seen})
    return [candidates[i] for i in order]


# --- Strategy runner --------------------------------------------------------------------------


class CorpusSearcher:
    """The strategies of E25 over one index: the app's own retrievers (`esg.indexing.retrieval`),
    each question embedded once, with or without a listwise LLM reranker after them."""

    def __init__(
        self,
        doc_ids: Sequence[str],
        chunks: Sequence[Chunk],
        collection: Any,
        embedder: CachedEmbedder,
        meta: dict[str, tuple[str, int | None]],
    ) -> None:
        self.doc_ids = list(doc_ids)
        self.chunks = list(chunks)
        self.by_id = {c.chunk_id: c for c in chunks}
        self.meta = meta
        self.embedding = idx_mod.StoredEmbeddingRetriever(
            collection, doc_ids, ret_mod.EMBEDDING_MODEL
        )
        self.embedding.embed_query = lambda texts: [embedder.vector(t) for t in texts]
        self.built: dict[str, Any] = {}

    def retriever(self, strategy: str) -> Any:
        """The first stage of a strategy, built once."""
        first = FIRST_STAGE.get(strategy, strategy)
        if first not in self.built:
            self.built[first] = self.build(first)
        return self.built[first]

    def build(self, first: str) -> Any:
        weight, header_weight = ret_mod.BM25_WEIGHT, HEADER_BM25_WEIGHT
        if first == "hybrid":
            bm25 = ret_mod.BM25Retriever(self.chunks)
            return ret_mod.HybridRetriever(bm25, self.embedding, weight)
        if first == "header_bm25":
            bm25 = ret_mod.BM25Retriever(prefix_chunks(self.chunks, self.meta))
            return ret_mod.HybridRetriever(bm25, self.embedding, header_weight)
        header = first != "stratified"
        return ret_mod.StratifiedHybridRetriever(
            self.doc_ids,
            self.chunks,
            self.embedding,
            self.meta,
            bm25_weight=header_weight if header else weight,
            header=header,
            by_year=first == "stratified_year",
        )

    def search(self, question: str, strategy: str, ask: Callable | None = None) -> list[Chunk]:
        ids = self.retriever(strategy).search(question, POOL)
        chunks = [self.by_id[i] for i in ids if i in self.by_id]
        if strategy in FIRST_STAGE:
            head = rerank_candidates(question, chunks[:RERANK_POOL], self.meta, ask=ask)
            chunks = head + chunks[RERANK_POOL:]
        return chunks


# --- Scoring ----------------------------------------------------------------------------------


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


def aggregate(rows: Sequence[dict[str, Any]]) -> dict[str, float]:
    keys = (
        "recall_at_5",
        "recall_at_10",
        "recall_at_budget",
        "full_hit_at_budget",
        "mrr_at_10",
        "context_recall_at_budget",
        "chunks_in_budget",
        "seconds",
    )
    out: dict[str, float] = {}
    for k in keys:
        vals = [float(r[k]) for r in rows if k in r]
        if vals:
            out[k] = sum(vals) / len(vals)
    return out


def log_to_mlflow(params: dict[str, Any], metrics: dict[str, float], rows: list[dict]) -> str:
    name = f"{params['benchmark']} · {params['strategy']}"
    return runs.log(EXPERIMENT, name, params, metrics, {"questions.json": {"questions": rows}})


def score_strategy(
    benchmark: RetrievalBenchmark,
    searcher: CorpusSearcher,
    strategy: str,
    label: str = "",
    extra: dict[str, float] | None = None,
    no_mlflow: bool = False,
) -> dict[str, float]:
    """One strategy's mean scores over the set, printed and logged under `label`; `extra` adds
    metrics or replaces the calls' cost."""
    label = label or strategy
    llm.USAGE.clear()
    rows = []
    for q in benchmark.questions:
        start = time.perf_counter()
        ranked = searcher.search(q.question, strategy)
        seconds = time.perf_counter() - start
        top = [c.chunk_id for c in ranked[:10]]
        rows.append(
            {"id": q.id, "type": q.type, "ranking": top, "seconds": seconds}
            | score_ranking(ranked, q)
        )
    cost = llm.usage_metrics().get("usage_cost_usd", 0.0)
    means = aggregate(rows) | {"cost_usd": cost} | (extra or {})
    print(
        f"  {label:30} R@5 {means['recall_at_5']:.3f} · R@10 {means['recall_at_10']:.3f} · "
        f"R@budget {means['recall_at_budget']:.3f} · fullHit {means['full_hit_at_budget']:.3f} · "
        f"MRR {means['mrr_at_10']:.3f} · {means['seconds']:.2f}s/q · ${means['cost_usd']:.4f}",
        flush=True,
    )
    if not no_mlflow:
        params = {
            "benchmark": benchmark.name,
            "strategy": label,
            "n_docs": len(benchmark.scope),
            "n_chunks": len(searcher.chunks),
            "n_questions": len(rows),
            "budget_words": BUDGET,
            "embedding_model": ret_mod.EMBEDDING_MODEL,
        }
        log_to_mlflow(params, means, rows)
    return means


def header_collection(
    chunks: Sequence[Chunk], meta: dict[str, tuple[str, int | None]], embed: Callable
) -> tuple[Any, dict[str, float]]:
    """The chunks embedded again with their company and year in front, in a store in memory, and
    what that took."""
    import uuid

    import chromadb

    llm.USAGE.clear()
    prefixed = prefix_chunks(chunks, meta)
    start = time.perf_counter()
    vectors = embed([c.text for c in prefixed])
    took = {
        "embed_seconds": time.perf_counter() - start,
        "cost_usd": llm.usage_metrics().get("usage_cost_usd", 0.0),
    }
    client = chromadb.EphemeralClient(chromadb.Settings(anonymized_telemetry=False))
    collection = client.create_collection(
        f"hdr-{uuid.uuid4().hex}", metadata={"hnsw:space": "cosine"}
    )
    for i in range(0, len(prefixed), 500):
        batch = prefixed[i : i + 500]
        collection.add(
            ids=[c.chunk_id for c in batch],
            embeddings=vectors[i : i + 500],
            documents=[c.text for c in batch],
            metadatas=[{"doc_id": c.doc_id} for c in batch],
        )
    return collection, took


def run_benchmark(
    benchmark: RetrievalBenchmark,
    strategies: Sequence[str] = STRATEGIES,
    with_header_embed: bool = False,
    no_mlflow: bool = False,
) -> dict[str, dict[str, float]]:
    chunks = idx_mod.load_chunks(benchmark.scope)
    missing = sorted(set(benchmark.scope) - {c.doc_id for c in chunks})
    if missing:
        raise RuntimeError(f"not indexed: {', '.join(missing)}")
    meta = doc_metadata(benchmark.scope)
    embed_question, embed_chunks = ret_mod.ollama_embed(ret_mod.EMBEDDING_MODEL)
    embedder = CachedEmbedder(embed_question)
    searcher = CorpusSearcher(benchmark.scope, chunks, idx_mod.store(), embedder, meta)

    # Embed every question first, so that no strategy's seconds include it
    llm.USAGE.clear()
    for q in benchmark.questions:
        embedder.vector(q.question)
    embed_cost = llm.usage_metrics().get("usage_cost_usd", 0.0)
    print(
        f"Benchmark {benchmark.name}: {len(benchmark.questions)} questions, "
        f"{len(benchmark.scope)} docs, {len(chunks)} chunks (query embed ${embed_cost:.4f})",
        flush=True,
    )
    found: dict[str, dict[str, float]] = {}
    for strategy in strategies:
        searcher.retriever(strategy)  # built before the clock starts, as in the app
        found[strategy] = score_strategy(benchmark, searcher, strategy, no_mlflow=no_mlflow)
    if with_header_embed:
        collection, took = header_collection(chunks, meta, embed_chunks)
        again = CorpusSearcher(benchmark.scope, chunks, collection, embedder, meta)
        for strategy in ("header_bm25", "stratified_year"):
            label = f"header_embed+{strategy}"
            again.retriever(strategy)
            found[label] = score_strategy(benchmark, again, strategy, label, took, no_mlflow)
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="E25: multi-report retrieval and reranker eval.")
    parser.add_argument(
        "--benchmark", nargs="+", default=["esg25_text", "esg5"],
        help="benchmark names from eval/retrieval/ or eval/qa_corpus/",
    )  # fmt: skip
    parser.add_argument("--strategy", nargs="+", choices=STRATEGIES, default=list(STRATEGIES))
    parser.add_argument("--with-header-embed", action="store_true")
    parser.add_argument("--no-mlflow", action="store_true")
    args = parser.parse_args(argv)
    for name in args.benchmark:
        bench = load_benchmark(name)
        run_benchmark(
            bench,
            strategies=args.strategy,
            with_header_embed=args.with_header_embed,
            no_mlflow=args.no_mlflow,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
