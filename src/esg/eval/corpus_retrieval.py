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
import math
import os
import sys
import time
from collections import defaultdict
from collections.abc import Callable, Sequence
from importlib.metadata import version
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, field_validator

from esg import paths
from esg.eval.corpus import CORPUS_DIR, Place, load_corpus
from esg.extraction import llm
from esg.indexing import index as idx_mod
from esg.indexing import retrieval as ret_mod
from esg.indexing.chunks import Chunk, within_budget
from esg.indexing.retrieval import (
    doc_metadata,
    mentioned_companies,
    mentioned_years,
    prefix_chunks,
    round_robin,
)
from esg.ingestion.manifest import display_name

RETRIEVAL_DIR = paths.EVAL / "retrieval"
EXPERIMENT = "retrieval_corpus"
PROMPT = "rerank_v1.md"
BUDGET = 1500
POOL = 50
RERANK_POOL = 24
SNIPPET_WORDS = 95

STRATEGIES = (
    "hybrid",
    "header_bm25",
    "stratified",
    "stratified_header",
    "stratified_year",
    "rerank",
    "stratified_rerank",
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
    prompt = (llm.PROMPTS / PROMPT).read_text(encoding="utf-8")
    prompt = prompt.replace("{{question}}", question).replace("{{candidates}}", "\n".join(lines))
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
    """Multi-report retriever supporting baseline hybrid, BM25 headers, company/year stratification,
    and listwise LLM reranking over a shared Chroma collection and cached query embeddings."""

    def __init__(
        self,
        doc_ids: Sequence[str],
        chunks: Sequence[Chunk],
        collection: Any,
        embedder: CachedEmbedder,
        meta: dict[str, tuple[str, int | None]],
        bm25_weight: float = ret_mod.BM25_WEIGHT,
    ) -> None:
        self.doc_ids = list(doc_ids)
        self.chunks = list(chunks)
        self.by_id = {c.chunk_id: c for c in chunks}
        self.collection = collection
        self.embedder = embedder
        self.meta = meta
        self.bm25_weight = bm25_weight

        self.bm25_plain = ret_mod.BM25Retriever(chunks)
        self.bm25_header = ret_mod.BM25Retriever(prefix_chunks(chunks, meta))
        self.companies = list(dict.fromkeys(meta[d][0] for d in doc_ids))
        self.docs_by_company: dict[str, list[str]] = defaultdict(list)
        for d in doc_ids:
            self.docs_by_company[meta[d][0]].append(d)
        self.chunks_by_doc: dict[str, list[Chunk]] = defaultdict(list)
        for c in chunks:
            self.chunks_by_doc[c.doc_id].append(c)
        self._bucket_bm25: dict[tuple[tuple[str, ...], bool], ret_mod.BM25Retriever] = {}

    def _bm25_for(self, docs: Sequence[str], use_header: bool) -> ret_mod.BM25Retriever:
        key = (tuple(sorted(docs)), use_header)
        if key not in self._bucket_bm25:
            subset = [c for d in docs for c in self.chunks_by_doc[d]]
            if use_header:
                subset = prefix_chunks(subset, self.meta)
            self._bucket_bm25[key] = ret_mod.BM25Retriever(subset)
        return self._bucket_bm25[key]

    def _dense_for(self, vec: list[float], docs: Sequence[str], k: int) -> list[str]:
        n_chunks = sum(len(self.chunks_by_doc[d]) for d in docs)
        if not n_chunks:
            return []
        where: dict[str, Any] = (
            {"doc_id": docs[0]} if len(docs) == 1 else {"doc_id": {"$in": list(docs)}}
        )
        found = self.collection.query(
            query_embeddings=[vec], n_results=min(k, n_chunks), where=where
        )
        return list(found["ids"][0])

    def _hybrid_bucket(
        self,
        question: str,
        vec: list[float],
        docs: Sequence[str],
        k: int,
        use_header: bool,
        bm25_weight: float,
    ) -> list[str]:
        if len(docs) == len(self.doc_ids):
            bm25 = self.bm25_header if use_header else self.bm25_plain
        else:
            bm25 = self._bm25_for(docs, use_header)
        dense = self._dense_for(vec, docs, max(k, ret_mod.CANDIDATES))
        sparse = bm25.search(question, max(k, ret_mod.CANDIDATES))
        return ret_mod.rrf([sparse, dense], weights=(bm25_weight, 1.0))[:k]

    def _buckets(self, question: str, stratify_years: bool) -> list[list[str]]:
        targets = mentioned_companies(question, self.companies) or list(self.companies)
        buckets: list[list[str]] = []
        for co in targets:
            co_docs = self.docs_by_company[co]
            if stratify_years and len(co_docs) > 1:
                years_avail = {self.meta[d][1] for d in co_docs if self.meta[d][1] is not None}
                asked_years = mentioned_years(question, years_avail)
                if asked_years:
                    for yr in asked_years:
                        yr_docs = [d for d in co_docs if self.meta[d][1] == yr]
                        if yr_docs:
                            buckets.append(yr_docs)
                    continue
            buckets.append(co_docs)
        return buckets

    def search(
        self,
        question: str,
        strategy: str,
        ask: Callable | None = None,
        pool: int = POOL,
    ) -> list[Chunk]:
        vec = self.embedder.vector(question)
        use_header = strategy in (
            "header_bm25",
            "stratified_header",
            "stratified_year",
            "stratified_rerank",
        )
        bm25_w = 0.25 if use_header else self.bm25_weight
        stratified = strategy in (
            "stratified",
            "stratified_header",
            "stratified_year",
            "stratified_rerank",
        )
        stratify_years = strategy in ("stratified_year", "stratified_rerank")

        if stratified:
            buckets = self._buckets(question, stratify_years=stratify_years)
            per_bucket = max(12, math.ceil(pool / max(len(buckets), 1)) + 4)
            ranked_buckets = [
                self._hybrid_bucket(question, vec, docs, per_bucket, use_header, bm25_w)
                for docs in buckets
            ]
            ids = round_robin(ranked_buckets, pool)
        else:
            ids = self._hybrid_bucket(question, vec, self.doc_ids, pool, use_header, bm25_w)

        chunks = [self.by_id[i] for i in ids if i in self.by_id]
        if strategy in ("rerank", "stratified_rerank"):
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
    import mlflow

    default = f"sqlite:///{paths.ROOT / 'mlflow.db'}"
    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", default))
    mlflow.set_experiment(EXPERIMENT)
    name = f"{params['benchmark']} · {params['strategy']}"
    with mlflow.start_run(run_name=name) as run:
        mlflow.log_params(params | {"package_version": version("esg-intelligence-assistant")})
        mlflow.log_metrics(metrics)
        mlflow.log_dict({"questions": rows}, "questions.json")
        return run.info.run_id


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
    collection = idx_mod.store()
    embed_q, embed_doc = ret_mod.ollama_embed(ret_mod.EMBEDDING_MODEL)
    embedder = CachedEmbedder(embed_q)
    searcher = CorpusSearcher(benchmark.scope, chunks, collection, embedder, meta)

    # Pre-warm query embeddings once so strategy latency excludes one-time embedder warmup
    llm.USAGE.clear()
    for q in benchmark.questions:
        embedder.vector(q.question)
    embed_cost = llm.usage_metrics().get("usage_cost_usd", 0.0)
    print(
        f"Benchmark {benchmark.name}: {len(benchmark.questions)} questions, "
        f"{len(benchmark.scope)} docs, {len(chunks)} chunks (query embed ${embed_cost:.4f})",
        flush=True,
    )

    summary_table: dict[str, dict[str, float]] = {}
    for strategy in strategies:
        llm.USAGE.clear()
        rows = []
        for q in benchmark.questions:
            start = time.perf_counter()
            ranked = searcher.search(q.question, strategy)
            secs = time.perf_counter() - start
            sc = score_ranking(ranked, q) | {"seconds": secs}
            rows.append(
                {
                    "id": q.id,
                    "type": q.type,
                    "ranking": [c.chunk_id for c in ranked[:10]],
                }
                | sc
            )
        means = aggregate(rows)
        cost = llm.usage_metrics().get("usage_cost_usd", 0.0)
        means["cost_usd"] = cost
        summary_table[strategy] = means
        print(
            f"  {strategy:18} R@5 {means['recall_at_5']:.3f} · "
            f"R@10 {means['recall_at_10']:.3f} · "
            f"R@budget {means['recall_at_budget']:.3f} · "
            f"fullHit {means['full_hit_at_budget']:.3f} · "
            f"MRR {means['mrr_at_10']:.3f} · "
            f"{means['seconds']:.2f}s/q · ${cost:.4f}",
            flush=True,
        )
        if not no_mlflow:
            params = {
                "benchmark": benchmark.name,
                "strategy": strategy,
                "n_docs": len(benchmark.scope),
                "n_chunks": len(chunks),
                "n_questions": len(rows),
                "budget_words": BUDGET,
                "embedding_model": ret_mod.EMBEDDING_MODEL,
            }
            log_to_mlflow(params, means, rows)

    if with_header_embed:
        import uuid

        import chromadb

        llm.USAGE.clear()
        prefixed = prefix_chunks(chunks, meta)
        t0 = time.perf_counter()
        vectors = embed_doc([c.text for c in prefixed])
        embed_secs = time.perf_counter() - t0
        embed_docs_cost = llm.usage_metrics().get("usage_cost_usd", 0.0)
        client = chromadb.EphemeralClient(chromadb.Settings(anonymized_telemetry=False))
        ephemeral = client.create_collection(
            f"hdr-{uuid.uuid4().hex}", metadata={"hnsw:space": "cosine"}
        )
        for start_i in range(0, len(prefixed), 500):
            batch = prefixed[start_i : start_i + 500]
            ephemeral.add(
                ids=[c.chunk_id for c in batch],
                embeddings=vectors[start_i : start_i + 500],
                documents=[c.text for c in batch],
                metadatas=[{"doc_id": c.doc_id} for c in batch],
            )
        hdr_searcher = CorpusSearcher(benchmark.scope, chunks, ephemeral, embedder, meta)
        for base in ("header_bm25", "stratified_year"):
            label = f"header_embed+{base}"
            rows = []
            for q in benchmark.questions:
                start = time.perf_counter()
                ranked = hdr_searcher.search(q.question, base)
                secs = time.perf_counter() - start
                rows.append(
                    {"id": q.id, "type": q.type} | score_ranking(ranked, q) | {"seconds": secs}
                )
            means = aggregate(rows)
            means["cost_usd"] = embed_docs_cost
            means["embed_seconds"] = embed_secs
            summary_table[label] = means
            print(
                f"  {label:30} R@5 {means['recall_at_5']:.3f} · "
                f"R@budget {means['recall_at_budget']:.3f} · "
                f"fullHit {means['full_hit_at_budget']:.3f} · "
                f"MRR {means['mrr_at_10']:.3f} · embed ${embed_docs_cost:.4f}",
                flush=True,
            )
            if not no_mlflow:
                params = {
                    "benchmark": benchmark.name,
                    "strategy": label,
                    "n_docs": len(benchmark.scope),
                    "n_chunks": len(chunks),
                    "n_questions": len(rows),
                    "budget_words": BUDGET,
                    "embedding_model": ret_mod.EMBEDDING_MODEL,
                }
                log_to_mlflow(params, means, rows)
    return summary_table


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
