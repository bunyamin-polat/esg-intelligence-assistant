"""E29: chunk size and small-to-big retrieval, scored on the app's search
(`python -m esg.eval.chunking`).

E5 chose section chunks of up to 380 words on the pilot's 20 questions. With 68 questions over
all 25 reports (`reports25`) and the reranker (E28), two questions are open: is 380 still the
right size, and does searching small chunks but reading their sections ("small to big", a parent
document retriever) find more?

- `section380`: the app's chunks (section text up to 380 words, one chunk per table row)
- `section200`, `section600`: the same with sections cut at 200 or 600 words
- `parent`: paragraphs (the "element" chunks of E5) are searched; each found paragraph stands
  for its section chunk of `section380`, which is what the answering model reads

Every variant is built as the index stage builds the app's index, into its own folder under
data/index/experiments/, and searched by the app's own `index.load_retriever`, so the only
difference is the chunks. Embeddings are kept in a cache by text, filled first from the app's
index: a chunk whose text did not change (every table row) is not embedded again.

Scores and rerankers as in E28 (`esg.eval.search`), in the MLflow experiment `chunking`.

    uv run python -m esg.eval.chunking --variant section380 section200 parent --rerank none
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from esg import paths
from esg.eval import search
from esg.extraction.kpi import read_elements
from esg.extraction.llm import pdf_of
from esg.indexing import index, retrieval
from esg.indexing.chunks import Chunk, chunk_elements

EXPERIMENTS = paths.INDEX / "experiments"
VARIANTS = {  # name: (strategy, size of a section in words)
    "section380": ("section", 380),
    "section200": ("section", 200),
    "section600": ("section", 600),
    "parent": ("element", None),
}
PARENT = "section380"
CHILDREN_PER_RESULT = 4  # paragraphs searched for each section asked for

Embed = Callable[[list[str]], list[list[float]]]


class EmbeddingCache:
    """Vectors by the embedding model and the text they embed, in a SQLite file."""

    def __init__(self, path: Path, model: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(path)
        self.con.execute("CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, vector TEXT)")
        self.model = model

    def key(self, text: str) -> str:
        return hashlib.sha256(f"{self.model}\0{text}".encode()).hexdigest()

    def get(self, texts: Sequence[str]) -> dict[str, list[float]]:
        out = {}
        for text in dict.fromkeys(texts):
            row = self.con.execute("SELECT vector FROM vectors WHERE key = ?", (self.key(text),))
            found = row.fetchone()
            if found:
                out[text] = json.loads(found[0])
        return out

    def put(self, vectors: dict[str, list[float]]) -> None:
        self.con.executemany(
            "INSERT OR REPLACE INTO vectors VALUES (?, ?)",
            [(self.key(text), json.dumps(vector)) for text, vector in vectors.items()],
        )
        self.con.commit()

    def embed(self, texts: Sequence[str], embed: Embed) -> list[list[float]]:
        """The texts' vectors, calling `embed` only for texts not in the cache."""
        known = self.get(texts)
        missing = [t for t in dict.fromkeys(texts) if t not in known]
        if missing:
            fresh = dict(zip(missing, embed(missing), strict=True))
            self.put(fresh)
            known |= fresh
        return [known[t] for t in texts]

    def prime(self, collection: Any) -> int:
        """Take the vectors the app's index already holds; returns how many."""
        stored = collection.get(include=["documents", "embeddings"])
        vectors = {
            text: list(map(float, vector))
            for text, vector in zip(stored["documents"], stored["embeddings"], strict=True)
        }
        self.put(vectors)
        return len(vectors)


def variant_chunks(doc_id: str, variant: str) -> list[Chunk]:
    strategy, size = VARIANTS[variant]
    options = {"size": size} if size else {}
    return chunk_elements(
        read_elements(doc_id), strategy, tables="rows", pdf_path=pdf_of(doc_id), **options
    )


def build(variant: str, docs: Sequence[str], cache: EmbeddingCache, embed: Embed) -> Path:
    """The variant's chunks and stored embeddings, as the index stage writes them, under
    data/index/experiments/<variant>; a report already there is kept."""
    folder = EXPERIMENTS / variant
    chunk_dir = folder / "chunks"
    chunk_dir.mkdir(parents=True, exist_ok=True)
    collection = index.store(folder)
    for doc_id in docs:
        path = chunk_dir / f"{doc_id}.jsonl"
        if path.exists() and index.is_stored(collection, doc_id):
            continue
        found = variant_chunks(doc_id, variant)
        vectors = cache.embed([c.text for c in found], embed)
        collection.delete(where={"doc_id": doc_id})
        if found:
            collection.add(
                ids=[c.chunk_id for c in found],
                embeddings=vectors,
                documents=[c.text for c in found],
                metadatas=[{"doc_id": doc_id} for c in found],
            )
        lines = "".join(json.dumps(asdict(c), ensure_ascii=False) + "\n" for c in found)
        path.write_text(lines, encoding="utf-8")
        print(f"{variant}: {doc_id} {len(found)} chunks", flush=True)
    return folder


def parent_map(children: Sequence[Chunk], parents: Sequence[Chunk]) -> dict[str, str]:
    """Each paragraph's or table row's section chunk in its own report: the one holding its first
    element (a row stands for the same row). Element ids repeat across reports."""
    by_element: dict[tuple[str, str], str] = {}
    by_row: dict[tuple[str, str, int], str] = {}
    for p in parents:
        if p.row is not None:
            by_row[(p.doc_id, p.element_ids[0], p.row)] = p.chunk_id
        else:
            for element_id in p.element_ids:
                by_element.setdefault((p.doc_id, element_id), p.chunk_id)
    out = {}
    for c in children:
        if c.row is not None:
            found = by_row.get((c.doc_id, c.element_ids[0], c.row))
        else:
            keys = [(c.doc_id, e) for e in c.element_ids]
            found = next((by_element[k] for k in keys if k in by_element), None)
        if found:
            out[c.chunk_id] = found
    return out


class ParentRetriever:
    """Searches the paragraphs and gives their sections, each once, in the order found."""

    def __init__(self, children: Any, parent_of: dict[str, str]) -> None:
        self.children = children
        self.parent_of = parent_of

    def search(self, question: str, k: int) -> list[str]:
        found = self.children.search(question, k * CHILDREN_PER_RESULT)
        parents = dict.fromkeys(self.parent_of[c] for c in found if c in self.parent_of)
        return list(parents)[:k]


def loaders(variant: str) -> tuple[Callable[..., Any], Callable[[Sequence[str]], list[Chunk]]]:
    """How the variant searches a scope, and the chunks its results name."""
    folder = EXPERIMENTS / variant
    if variant != "parent":

        def load(scope: list[str], rerank_with: str = "none") -> Any:
            return index.load_retriever(scope, folder / "chunks", folder, rerank_with)

        return load, lambda scope: index.load_chunks(scope, folder / "chunks")

    parents_dir = EXPERIMENTS / PARENT / "chunks"

    def load_parent(scope: list[str], rerank_with: str = "none") -> Any:
        children = index.load_retriever(scope, folder / "chunks", folder, rerank_with)
        mapping = parent_map(
            index.load_chunks(scope, folder / "chunks"), index.load_chunks(scope, parents_dir)
        )
        return ParentRetriever(children, mapping)

    return load_parent, lambda scope: index.load_chunks(scope, parents_dir)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chunk size and small-to-big retrieval (E29).")
    parser.add_argument("--variant", nargs="+", choices=list(VARIANTS), default=list(VARIANTS))
    parser.add_argument("--set", nargs="+", default=list(search.SETS), dest="sets")
    parser.add_argument("--rerank", nargs="+", default=["none"])
    parser.add_argument("--wording", choices=["question", "paraphrase"], default="question")
    parser.add_argument("--across", action="store_true", help="search every report of the set")
    parser.add_argument("--no-mlflow", action="store_true")
    args = parser.parse_args(argv)
    model = retrieval.SETTINGS["embedding_model"]
    cache = EmbeddingCache(EXPERIMENTS / "embeddings.sqlite", model)
    print(f"cache primed with {cache.prime(index.store())} vectors of the app's index")
    _, embed_documents = retrieval.ollama_embed(model)
    variants = list(dict.fromkeys(([PARENT] if "parent" in args.variant else []) + args.variant))
    sets = [search.load_set(name) for name in args.sets]
    docs = sorted({d for bench in sets for d in bench.scope})
    for variant in variants:
        build(variant, docs, cache, embed_documents)
    rerankers = list(dict.fromkeys(["none", *args.rerank]))
    print(search.HEADER)
    for variant in args.variant:
        load, chunks_of = loaders(variant)
        for bench in sets:
            results, costs = search.run(
                bench, rerankers, args.wording, args.across, load=load, chunks_of=chunks_of
            )
            search.report(bench, results, costs, variant, args, experiment="chunking")
    return 0


if __name__ == "__main__":
    sys.exit(main())
