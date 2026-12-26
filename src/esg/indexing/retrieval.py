"""Find the chunks that answer a question, in one of four ways (experiment E6):

- keyword: the number of different question words a chunk contains, like a search with
  Ctrl+F for every word. The simplest baseline.
- bm25: BM25 ranking: a word counts more when it is rare in the report, and long chunks do
  not win just by being long.
- embedding: the question and the chunks as vectors from an embedding model, stored and
  searched in ChromaDB by cosine similarity. Finds paraphrases that share no word.
- hybrid: BM25 and embedding rankings merged with reciprocal rank fusion (RRF).

Words are lowercased, English stopwords dropped and the rest stemmed ("emissions" and
"emission" are the same word); numbers stay whole ("12,952"). Every retriever answers
`search(question, k)` with chunk ids, best first.
"""

from __future__ import annotations

import math
import re
import uuid
from collections import defaultdict
from collections.abc import Callable, Sequence
from functools import cache
from typing import Any

import bm25s
import Stemmer
from bm25s.stopwords import STOPWORDS_EN_PLUS

from esg.indexing.chunks import Chunk
from esg.llm import model_config

RETRIEVERS = ("keyword", "bm25", "embedding", "hybrid")
SETTINGS = model_config("retrieval")  # configs/models.yaml, chosen in E5, E6 and E6b
EMBEDDING_MODEL = SETTINGS["embedding_model"]
RRF_K = SETTINGS["rrf_k"]  # damps the weight of the top ranks
CANDIDATES = SETTINGS["candidates"]  # how deep each ranking goes before fusion
BM25_WEIGHT = SETTINGS.get("bm25_weight", 1.0)  # BM25's say in the fusion, the embeddings' is 1

EMBED_TIMEOUT_S = 60  # per attempt of a batch of 32 texts; the client tries three times

TOKEN = re.compile(r"\d+(?:[.,]\d+)*|[a-z][a-z0-9]*")
STOPWORDS = frozenset(STOPWORDS_EN_PLUS)

# The query and document templates of each embedding model. nomic-embed-text takes the task
# prefixes of its model card. Qwen3-Embedding's card asks for an instruction before the query,
# but through Ollama it lowered recall on the QA gold set (element chunks, recall@5 0.265 with
# it, 0.441 without), so the query goes in plain.
# EmbeddingGemma (1 and 2) takes the retrieval prompts of its model card; BGE-M3 needs none.
PROMPTS = {
    "qwen3-embedding": ("{text}", "{text}"),
    "nomic-embed-text": ("search_query: {text}", "search_document: {text}"),
    "embeddinggemma": ("task: search result | query: {text}", "title: none | text: {text}"),
    "bge-m3": ("{text}", "{text}"),
    "openrouter:": ("{text}", "{text}"),  # API models take the text as it is (E13)
}


def prompts_of(model: str) -> tuple[str, str]:
    """The (query, document) templates of an embedding model; a server of your own takes the
    text as it is."""
    from esg import llm

    where, name_there = llm.provider(model)
    if where not in ("openrouter", "ollama"):
        return ("{text}", "{text}")
    model = name_there if where == "ollama" else model
    for name, prompts in PROMPTS.items():
        if model.startswith(name):
            return prompts
    raise ValueError(f"no prompts for embedding model {model!r}: add its templates to PROMPTS")


Embed = Callable[[list[str]], list[list[float]]]


@cache
def stemmer() -> Stemmer.Stemmer:
    return Stemmer.Stemmer("english")


def tokenize(texts: Sequence[str]) -> list[list[str]]:
    out = []
    for text in texts:
        words = [w for w in TOKEN.findall(text.lower()) if w not in STOPWORDS]
        out.append([w if w[0].isdigit() else stemmer().stemWord(w) for w in words])
    return out


class KeywordRetriever:
    def __init__(self, chunks: Sequence[Chunk]) -> None:
        self.ids = [c.chunk_id for c in chunks]
        self.tokens = [set(t) for t in tokenize([c.text for c in chunks])]

    def search(self, question: str, k: int) -> list[str]:
        words = set(tokenize([question])[0])
        scored = [(len(words & tokens), i) for i, tokens in enumerate(self.tokens)]
        ranked = sorted((s for s in scored if s[0] > 0), key=lambda s: (-s[0], s[1]))
        return [self.ids[i] for _, i in ranked[:k]]  # ties: the earlier chunk first


class BM25Retriever:
    def __init__(self, chunks: Sequence[Chunk]) -> None:
        self.ids = [c.chunk_id for c in chunks]
        self.index = bm25s.BM25()
        self.index.index(tokenize([c.text for c in chunks]), show_progress=False)

    def search(self, question: str, k: int) -> list[str]:
        words = tokenize([question])[0]
        if not words:
            return []
        docs, scores = self.index.retrieve(
            [words], k=min(k, len(self.ids)), show_progress=False, n_threads=1
        )
        return [self.ids[d] for d, s in zip(docs[0], scores[0], strict=True) if s > 0]


def ollama_embed(model: str) -> tuple[Embed, Embed]:
    """Functions that embed questions and chunks with an Ollama model, with its prompts; a model
    named `openrouter:<id>` is called through OpenRouter's embeddings API instead (E13), and one
    on a server of your own (configs/models.yaml `servers`) through that server's."""
    from esg import llm

    query, document = prompts_of(model)
    where, model = llm.provider(model)
    if where == "openrouter":
        return openrouter_embed(model, query, document)
    if where != "ollama":
        server = llm.servers()[where]
        key = llm.secret(server["key"]) if server.get("key") else None
        return openrouter_embed(model, query, document, server["base_url"], key or "none")
    import ollama  # only the embedding runs need Ollama

    client = ollama.Client()

    def embed(template: str) -> Embed:
        def run(texts: list[str]) -> list[list[float]]:
            inputs = [template.format(text=t) for t in texts]
            out: list[list[float]] = []
            for start in range(0, len(inputs), 32):
                out.extend(client.embed(model=model, input=inputs[start : start + 32]).embeddings)
            return out

        return run

    return embed(query), embed(document)


def openrouter_embed(
    model: str, query: str, document: str, base_url: str | None = None, key: str | None = None
) -> tuple[Embed, Embed]:
    """Embedding functions over OpenRouter's OpenAI-compatible API, or another server's with
    `base_url`; tokens and cost go to the LLM usage ledger like a chat call's."""
    from openai import OpenAI

    from esg import llm

    client = OpenAI(
        base_url=base_url or llm.OPENROUTER_URL,
        api_key=key or llm.secret("OPENROUTER_API_KEY"),
        timeout=EMBED_TIMEOUT_S,
    )

    def embed(template: str) -> Embed:
        def run(texts: list[str]) -> list[list[float]]:
            out: list[list[float]] = []
            for start in range(0, len(texts), 32):
                batch = [template.format(text=t) for t in texts[start : start + 32]]
                reply = client.embeddings.create(model=model, input=batch)
                out.extend(d.embedding for d in sorted(reply.data, key=lambda d: d.index))
                llm.add_usage(
                    calls=1,
                    input_tokens=getattr(reply.usage, "prompt_tokens", 0) or 0,
                    cost_usd=float(getattr(reply.usage, "cost", 0.0) or 0.0),
                )
            return out

        return run

    return embed(query), embed(document)


class EmbeddingRetriever:
    """Chunks embedded once and kept in an in-memory ChromaDB collection (cosine distance)."""

    def __init__(
        self,
        chunks: Sequence[Chunk],
        embed: Embed | None = None,
        embed_query: Embed | None = None,
        model: str = EMBEDDING_MODEL,
    ) -> None:
        import chromadb  # the `index` dependency group

        if embed is None:
            embed_query, embed = ollama_embed(model)
        self.embed_query = embed_query or embed
        # In-memory clients of one process share their collections: every retriever needs a
        # name of its own, or a second one with the same name fails.
        client = chromadb.EphemeralClient(chromadb.Settings(anonymized_telemetry=False))
        name = f"chunks-{uuid.uuid4().hex}"
        self.collection = client.create_collection(name, metadata={"hnsw:space": "cosine"})
        if chunks:
            self.collection.add(
                ids=[c.chunk_id for c in chunks],
                documents=[c.text for c in chunks],
                embeddings=embed([c.text for c in chunks]),
            )
        self.size = len(chunks)

    def search(self, question: str, k: int) -> list[str]:
        if not self.size:
            return []
        found = self.collection.query(
            query_embeddings=self.embed_query([question]), n_results=min(k, self.size)
        )
        return list(found["ids"][0])


def rrf(
    rankings: Sequence[Sequence[str]], k: int = RRF_K, weights: Sequence[float] | None = None
) -> list[str]:
    """Reciprocal rank fusion: each ranking gives a chunk weight / (k + rank); highest sum
    first. Without weights every ranking counts the same."""
    weights = weights or [1.0] * len(rankings)
    scores: dict[str, float] = {}
    for ranking, weight in zip(rankings, weights, strict=True):
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + weight / (k + rank)
    return sorted(scores, key=lambda c: -scores[c])


class HybridRetriever:
    """BM25 and embeddings fused by reciprocal rank fusion; `bm25_weight` below 1 lets the
    embeddings lead, so a paraphrase's word matches do not pull the wrong chunks up (E13b)."""

    def __init__(
        self, bm25: BM25Retriever, embedding: Any, bm25_weight: float | None = None
    ) -> None:
        self.parts = (bm25, embedding)
        self.weights = (BM25_WEIGHT if bm25_weight is None else bm25_weight, 1.0)

    def search(self, question: str, k: int) -> list[str]:
        rankings = [r.search(question, CANDIDATES) for r in self.parts]
        return rrf(rankings, weights=self.weights)[:k]


# --- Multi-report stratified retrieval (E25) --------------------------------------------------

YEAR_RE = re.compile(r"\b(?:(?:FY|CY)\s*(\d{2}|\d{4})|(20\d{2}))\b", re.IGNORECASE)
ACROSS = model_config("retrieval_across_reports")  # configs/models.yaml, chosen in E25
HEADER_BM25_WEIGHT = ACROSS.get("header_bm25_weight", 0.25)  # company/year-prefixed BM25


def doc_metadata(doc_ids: Sequence[str]) -> dict[str, tuple[str, int | None]]:
    """Map each `doc_id` to `(company_key, coverage_fiscal_year)` from manifest or doc_id stem."""
    from esg.ingestion.manifest import load_reports

    by_id = {r.doc_id: (r.company, r.coverage_fiscal_year) for r in load_reports()}
    out: dict[str, tuple[str, int | None]] = {}
    for doc_id in doc_ids:
        if doc_id in by_id:
            out[doc_id] = by_id[doc_id]
        else:
            parts = doc_id.split("_")
            year = next((int(p[2:]) for p in parts if p.startswith("fy") and p[2:].isdigit()), None)
            out[doc_id] = (parts[0], year)
    return out


def chunk_header(doc_id: str, meta: dict[str, tuple[str, int | None]]) -> str:
    """Short company and fiscal-year prefix prepended to chunks for multi-report BM25 (E25)."""
    from esg.ingestion.manifest import display_name

    company, fy = meta.get(doc_id, (doc_id.split("_")[0], None))
    name = display_name(company)
    return f"{name} FY{fy} {fy}" if fy else name


def prefix_chunks(chunks: Sequence[Chunk], meta: dict[str, tuple[str, int | None]]) -> list[Chunk]:
    """Copy chunks with `<Company> FY<year> <year>` prepended to `text` for BM25 indexing."""
    return [
        Chunk(
            chunk_id=c.chunk_id,
            doc_id=c.doc_id,
            strategy=c.strategy,
            text=f"{chunk_header(c.doc_id, meta)}\n{c.text}",
            pages=c.pages,
            element_ids=c.element_ids,
            boxes=c.boxes,
            row=c.row,
        )
        for c in chunks
    ]


def mentioned_companies(question: str, companies: Sequence[str]) -> list[str]:
    """Which companies in `companies` are explicitly named (or aliased) in `question`."""
    from esg.ingestion.manifest import display_name, load_companies

    cfg = load_companies()
    low = question.lower()
    found: list[str] = []
    for co in companies:
        terms = [co, display_name(co)]
        entry = cfg.get(co) or {}
        if entry.get("name"):
            terms.append(str(entry["name"]))
        terms.extend(str(a) for a in (entry.get("aliases") or ()))
        if any(re.search(rf"\b{re.escape(t.lower())}\b", low) for t in terms if t):
            found.append(co)
    return found


def mentioned_years(question: str, available_years: set[int]) -> list[int]:
    """Which report fiscal years present in `available_years` are named in `question`."""
    found: list[int] = []
    for m in YEAR_RE.finditer(question):
        raw = m.group(1) or m.group(2)
        year = 2000 + int(raw) if len(raw) == 2 else int(raw)
        if year in available_years and year not in found:
            found.append(year)
    return found


def round_robin(buckets: Sequence[Sequence[str]], limit: int) -> list[str]:
    """Interleave ranked chunk ids evenly across buckets without duplicates."""
    out: list[str] = []
    seen: set[str] = set()
    iters = [iter(b) for b in buckets]
    while iters and len(out) < limit:
        active = []
        for it in iters:
            nxt = next((cid for cid in it if cid not in seen), None)
            if nxt is not None:
                seen.add(nxt)
                out.append(nxt)
                if len(out) >= limit:
                    return out
                active.append(it)
        iters = active
    return out


class StratifiedHybridRetriever:
    """Company- and year-balanced hybrid retriever for multi-report queries (E25).

    Embeds the question once, runs hybrid (company/year-prefixed BM25 + Chroma cosine) within each
    target `(company[, year])` bucket, and interleaves results round-robin so no verbose report
    can starve another out of the 1,500-word context budget. E25 also measured it without the
    company and year before each chunk (`header`) and without a bucket per year (`by_year`).
    """

    def __init__(
        self,
        doc_ids: Sequence[str],
        chunks: Sequence[Chunk],
        embedding: Any,
        meta: dict[str, tuple[str, int | None]] | None = None,
        bm25_weight: float = HEADER_BM25_WEIGHT,
        header: bool = True,
        by_year: bool = True,
    ) -> None:
        self.header = header
        self.by_year = by_year
        self.doc_ids = list(doc_ids)
        self.embedding = embedding
        self.meta = meta or doc_metadata(doc_ids)
        self.bm25_weight = bm25_weight
        self.companies = list(dict.fromkeys(self.meta[d][0] for d in doc_ids))
        self.docs_by_company: dict[str, list[str]] = defaultdict(list)
        for d in doc_ids:
            self.docs_by_company[self.meta[d][0]].append(d)
        self.chunks_by_doc: dict[str, list[Chunk]] = defaultdict(list)
        for c in chunks:
            self.chunks_by_doc[c.doc_id].append(c)
        self._bm25: dict[tuple[str, ...], BM25Retriever] = {}
        # Pre-build per-company BM25 indexes once at load time so query latency stays ~50 ms
        for co_docs in self.docs_by_company.values():
            self._bm25_for(co_docs)

    def _bm25_for(self, docs: Sequence[str]) -> BM25Retriever:
        key = tuple(sorted(docs))
        if key not in self._bm25:
            subset = [c for d in docs for c in self.chunks_by_doc[d]]
            self._bm25[key] = BM25Retriever(
                prefix_chunks(subset, self.meta) if self.header else subset
            )
        return self._bm25[key]

    def _buckets(self, question: str) -> list[list[str]]:
        targets = mentioned_companies(question, self.companies) or list(self.companies)
        buckets: list[list[str]] = []
        for co in targets:
            co_docs = self.docs_by_company[co]
            if self.by_year and len(co_docs) > 1:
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

    def search(self, question: str, k: int) -> list[str]:
        buckets = self._buckets(question)
        if not buckets:
            return []
        vector = self.embedding.embed_one(question)
        if vector is None:
            return []
        per_bucket = max(12, math.ceil(k / len(buckets)) + 4)
        depth = max(per_bucket, CANDIDATES)
        ranked_buckets = []
        for docs in buckets:
            n_avail = sum(len(self.chunks_by_doc[d]) for d in docs)
            if not n_avail:
                continue
            lim = min(depth, n_avail)
            dense = self.embedding.search_vector(vector, lim, docs)
            sparse = self._bm25_for(docs).search(question, lim)
            ranked_buckets.append(
                rrf([sparse, dense], weights=(self.bm25_weight, 1.0))[:per_bucket]
            )
        return round_robin(ranked_buckets, k)


def make_retriever(
    name: str,
    chunks: Sequence[Chunk],
    embed: Embed | None = None,
    model: str = EMBEDDING_MODEL,
    bm25_weight: float | None = None,
):
    """A retriever over `chunks`. `embed` replaces the embedding model (tests)."""
    if name == "keyword":
        return KeywordRetriever(chunks)
    if name == "bm25":
        return BM25Retriever(chunks)
    if name == "embedding":
        return EmbeddingRetriever(chunks, embed, model=model)
    if name == "hybrid":
        return HybridRetriever(
            BM25Retriever(chunks), EmbeddingRetriever(chunks, embed, model=model), bm25_weight
        )
    raise ValueError(f"unknown retriever {name!r}; choose from {RETRIEVERS}")
