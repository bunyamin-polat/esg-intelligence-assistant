"""Find the chunks that answer a question, in one of four ways (experiment E6):

- keyword: the number of different question words a chunk contains, like a search with
  Ctrl+F for every word. The simplest baseline.
- bm25: BM25 ranking: a word counts more when it is rare in the report, and long chunks do
  not win just by being long.
- embedding: the question and the chunks as vectors from an embedding model (Ollama), stored
  and searched in ChromaDB by cosine similarity. Finds paraphrases that share no word.
- hybrid: BM25 and embedding rankings merged with reciprocal rank fusion (RRF).

Words are lowercased, English stopwords dropped and the rest stemmed ("emissions" and
"emission" are the same word); numbers stay whole ("12,952"). Every retriever answers
`search(question, k)` with chunk ids, best first.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Sequence
from functools import cache
from typing import Any

import bm25s
import Stemmer
from bm25s.stopwords import STOPWORDS_EN_PLUS

from esg.extraction.llm import model_config
from esg.indexing.chunks import Chunk

RETRIEVERS = ("keyword", "bm25", "embedding", "hybrid")
SETTINGS = model_config("retrieval")  # configs/models.yaml, chosen in E5, E6 and E6b
EMBEDDING_MODEL = SETTINGS["embedding_model"]
RRF_K = SETTINGS["rrf_k"]  # damps the weight of the top ranks
CANDIDATES = SETTINGS["candidates"]  # how deep each ranking goes before fusion
BM25_WEIGHT = SETTINGS.get("bm25_weight", 1.0)  # BM25's say in the fusion, the embeddings' is 1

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
    """The (query, document) templates of an embedding model."""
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
    named `openrouter:<id>` is called through OpenRouter's embeddings API instead (E13)."""
    query, document = prompts_of(model)
    if model.startswith("openrouter:"):
        return openrouter_embed(model.removeprefix("openrouter:"), query, document)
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


def openrouter_embed(model: str, query: str, document: str) -> tuple[Embed, Embed]:
    """Embedding functions over OpenRouter's OpenAI-compatible API; tokens and cost go to the
    LLM usage ledger like a chat call's."""
    from openai import OpenAI

    from esg.extraction import llm

    client = OpenAI(base_url=llm.OPENROUTER_URL, api_key=llm.secret("OPENROUTER_API_KEY"))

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
