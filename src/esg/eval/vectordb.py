"""E30: the vector store, compared on the app's own vectors
(`uv run --group vectordb python -m esg.eval.vectordb`).

The app keeps its chunk embeddings (Voyage 4 large) in ChromaDB, embedded in the process. Would
another store change what a search finds, how fast it answers, or what the app could do? The
vectors are taken from the app's index as they are, so no text is embedded again, and every store
is built from them into data/index/experiments/vectordb/ and asked the same queries:

- exact: every vector compared (NumPy): the true nearest neighbours, the reference
- chroma: the app's store, an HNSW graph, built as the index stage builds it (cosine)
- lancedb: columnar Lance files, read in process; searched by a full scan, or through an IVF-PQ
  index (vectors in partitions, compressed)
- qdrant: Qdrant's client in local mode. It has the API of a Qdrant server, but local mode is a
  plain Python scan meant for tests: its results count, its speed does not

Per store and query: the share of the exact 50 nearest chunks it returns, within the question's
reports as the app filters them, and its milliseconds; per store, the seconds to build and the
size on disk. Then the app's search (BM25 + embeddings, no reranker) runs on the 68 `reports25`
questions with each store in place of Chroma, to see whether a difference reaches the evidence.
"""

from __future__ import annotations

import argparse
import os
import shutil
import statistics
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from esg import paths
from esg.eval import search
from esg.indexing import index, retrieval

FOLDER = paths.INDEX / "experiments" / "vectordb"
K = 50  # candidates a search asks the embeddings for, as the app does
Vector = list[float]


class Exact:
    name = "exact"

    def __init__(self, ids: list[str], docs: list[str], vectors: np.ndarray) -> None:
        self.ids, self.docs = np.array(ids), np.array(docs)
        self.unit = vectors / np.linalg.norm(vectors, axis=1, keepdims=True)

    def search(self, vector: Vector, k: int, doc_ids: Sequence[str]) -> list[str]:
        mask = np.isin(self.docs, list(doc_ids))
        q = np.asarray(vector, dtype=np.float32)
        scores = self.unit[mask] @ (q / np.linalg.norm(q))
        top = np.argsort(-scores)[:k]
        return list(self.ids[mask][top])


class Chroma:
    name = "chroma"

    def __init__(self, folder: Path, ids, docs, vectors) -> None:
        import chromadb

        client = chromadb.PersistentClient(
            path=str(folder), settings=chromadb.Settings(anonymized_telemetry=False)
        )
        self.collection = client.create_collection("chunks", metadata={"hnsw:space": "cosine"})
        for start in range(0, len(ids), 500):
            self.collection.add(
                ids=ids[start : start + 500],
                embeddings=vectors[start : start + 500].tolist(),
                metadatas=[{"doc_id": d} for d in docs[start : start + 500]],
            )

    def search(self, vector: Vector, k: int, doc_ids: Sequence[str]) -> list[str]:
        docs = list(doc_ids)
        where = {"doc_id": docs[0]} if len(docs) == 1 else {"doc_id": {"$in": docs}}
        found = self.collection.query(query_embeddings=[vector], n_results=k, where=where)
        return list(found["ids"][0])


class Lance:
    def __init__(self, folder: Path, ids, docs, vectors, indexed=False, refine: int = 0) -> None:
        import lancedb
        from lancedb.index import IvfPq

        self.name = "lancedb" + ("_ivfpq" if indexed else "") + ("_refine" if refine else "")
        self.refine = refine
        db = lancedb.connect(str(folder))
        rows = [
            {"id": i, "doc_id": d, "vector": v} for i, d, v in zip(ids, docs, vectors, strict=True)
        ]
        self.table = db.create_table("chunks", data=rows)
        if indexed:  # 32 partitions: about 350 vectors each; 64 sub-vectors of 16 dimensions
            config = IvfPq(distance_type="cosine", num_partitions=32, num_sub_vectors=64)
            self.table.create_index("vector", config=config)

    def search(self, vector: Vector, k: int, doc_ids: Sequence[str]) -> list[str]:
        listed = ", ".join("'" + d.replace("'", "''") + "'" for d in doc_ids)
        query = self.table.search(vector).distance_type("cosine")
        if self.refine:  # read refine × k candidates from the index, rank them by full vectors
            query = query.refine_factor(self.refine)
        found = query.where(f"doc_id IN ({listed})", prefilter=True).select(["id"]).limit(k)
        return [row["id"] for row in found.to_list()]


class Qdrant:
    name = "qdrant"

    def __init__(self, folder: Path, ids, docs, vectors) -> None:
        from qdrant_client import QdrantClient, models

        self.models = models
        self.client = QdrantClient(path=str(folder))
        self.client.create_collection(
            "chunks",
            vectors_config=models.VectorParams(
                size=vectors.shape[1], distance=models.Distance.COSINE
            ),
        )
        points = [
            models.PointStruct(id=n, vector=v.tolist(), payload={"chunk_id": i, "doc_id": d})
            for n, (i, d, v) in enumerate(zip(ids, docs, vectors, strict=True))
        ]
        for start in range(0, len(points), 500):
            self.client.upsert("chunks", points=points[start : start + 500])

    def search(self, vector: Vector, k: int, doc_ids: Sequence[str]) -> list[str]:
        m = self.models
        where = m.Filter(must=[m.FieldCondition(key="doc_id", match=m.MatchAny(any=list(doc_ids)))])
        found = self.client.query_points(
            "chunks", query=vector, query_filter=where, limit=k, with_payload=["chunk_id"]
        ).points
        return [p.payload["chunk_id"] for p in found]


def export() -> tuple[list[str], list[str], np.ndarray]:
    """The app's chunk ids, their reports and their vectors."""
    stored = index.store().get(include=["embeddings", "metadatas"])
    vectors = np.asarray(stored["embeddings"], dtype=np.float32)
    return list(stored["ids"]), [m["doc_id"] for m in stored["metadatas"]], vectors


def size(folder: Path) -> int:
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())


def build(kind: str, ids, docs, vectors) -> tuple[Any, float, int]:
    folder = FOLDER / kind
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    start = time.perf_counter()
    store = {
        "chroma": lambda: Chroma(folder, ids, docs, vectors),
        "lancedb": lambda: Lance(folder, ids, docs, vectors),
        "lancedb_ivfpq": lambda: Lance(folder, ids, docs, vectors, indexed=True),
        "lancedb_ivfpq_refine": lambda: Lance(folder, ids, docs, vectors, indexed=True, refine=10),
        "qdrant": lambda: Qdrant(folder, ids, docs, vectors),
    }[kind]()
    return store, time.perf_counter() - start, size(folder)


class Embedded:
    """A store in place of the app's Chroma under its retrievers (StoredEmbeddingRetriever)."""

    def __init__(self, store: Any, doc_ids: Sequence[str], embed: Callable[[str], Vector]) -> None:
        self.store, self.doc_ids, self.embed = store, list(doc_ids), embed

    def embed_one(self, question: str) -> Vector:
        return self.embed(question)

    def search_vector(self, vector: Vector, k: int, doc_ids: Sequence[str] | None = None):
        return self.store.search(vector, k, self.doc_ids if doc_ids is None else doc_ids)

    def search(self, question: str, k: int) -> list[str]:
        return self.search_vector(self.embed(question), k)


def loader(store: Any, embed: Callable[[str], Vector]) -> Callable[..., Any]:
    """The app's retriever for a scope (index.load_retriever), with `store` for the embeddings."""

    def load(scope: list[str], rerank_with: str = "none") -> Any:
        found = index.load_chunks(scope)
        embedded = Embedded(store, scope, embed)
        if len(scope) > 1 and retrieval.ACROSS.get("strategy") == "stratified_year":
            return retrieval.StratifiedHybridRetriever(scope, found, embedded)
        return retrieval.HybridRetriever(retrieval.BM25Retriever(found), embedded)

    return load


def queries(sets: Sequence[Any], across: bool) -> list[tuple[str, tuple[str, ...]]]:
    out = []
    for bench in sets:
        for q in bench.questions:
            out.append((q.question, search.scope_of(q, bench, across)))
    return out


def compare(stores: dict[str, Any], exact: Exact, asked, vector_of) -> dict[str, dict[str, float]]:
    """Per store: the share of the exact 50 it finds, and its milliseconds (median, 95th)."""
    out = {}
    for name, store in stores.items():
        shares, ms = [], []
        for question, scope in asked:
            vector = vector_of(question)
            truth = set(exact.search(vector, K, scope))
            start = time.perf_counter()
            found = store.search(vector, K, scope)
            ms.append((time.perf_counter() - start) * 1000)
            shares.append(len(truth & set(found)) / len(truth) if truth else 1.0)
        out[name] = {
            "recall_vs_exact": statistics.mean(shares),
            "worst_recall": min(shares),
            "ms_median": statistics.median(ms),
            "ms_p95": sorted(ms)[int(0.95 * (len(ms) - 1))],
        }
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The vector store, compared (E30).")
    parser.add_argument(
        "--store", nargs="+", default=["chroma", "lancedb", "lancedb_ivfpq", "qdrant"]
    )
    parser.add_argument("--set", nargs="+", default=["reports25", "esg25_text"], dest="sets")
    args = parser.parse_args(argv)
    ids, docs, vectors = export()
    print(f"{len(ids)} vectors of {vectors.shape[1]} dimensions from the app's index")
    exact = Exact(ids, docs, vectors)
    stores, built = {}, {}
    for kind in args.store:
        stores[kind], seconds, bytes_ = build(kind, ids, docs, vectors)
        built[kind] = (seconds, bytes_)
        print(f"  built {kind:14} in {seconds:6.1f} s, {bytes_ / 1e6:7.1f} MB on disk", flush=True)
    sets = [search.load_set(name) for name in args.sets]
    embed_query = retrieval.ollama_embed(retrieval.SETTINGS["embedding_model"])[0]
    cache: dict[str, Vector] = {}

    def vector_of(question: str) -> Vector:
        if question not in cache:
            cache[question] = embed_query([question])[0]
        return cache[question]

    for across in (False, True):
        asked = queries(sets, across)
        found = compare(stores, exact, asked, vector_of)
        where = "among all reports of a set" if across else "within each question's own reports"
        print(f"\n{len(asked)} queries, top {K}, {where}")
        for name, m in found.items():
            print(
                f"  {name:14} recall vs exact {m['recall_vs_exact']:.3f}"
                f" (worst {m['worst_recall']:.2f}) · {m['ms_median']:6.1f} ms median,"
                f" {m['ms_p95']:6.1f} ms p95"
            )
    print("\nThe app's search (BM25 + embeddings, no reranker) with each store:")
    print(search.HEADER)
    args.wording, args.no_mlflow = "question", os.environ.get("ESG_VECTORDB_MLFLOW") != "1"
    for name, store in {"exact": exact, **stores}.items():
        for across in (False, True):
            args.across = across
            bench = sets[0]
            rows, costs = search.run(
                bench, ["none"], "question", across, load=loader(store, vector_of)
            )
            search.report(
                bench, rows, costs, name + (" ·all" if across else ""), args, experiment="vectordb"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
