"""Stage `index`: chunk each report and embed its chunks -> data/processed/chunks/, data/index/.

For every report the pipeline builds (or given with `--docs`) the stage reads the clean
output, splits it as configs/models.yaml `retrieval` says (section chunks, every table row a
chunk of its own; chosen in E5, E6 and E6b) and writes:

- `data/processed/chunks/<doc_id>.jsonl`: one chunk per line, with its text, pages, element ids,
  boxes and table row
- the chunks' embeddings in the persistent ChromaDB collection `chunks` (data/index/chroma), one
  entry per chunk with its doc_id
- `data/processed/chunks/<doc_id>.meta.json`, last: fingerprints of the inputs, counts, duration

A report is skipped when its meta records the same clean output, retrieval settings and chunking
code, and its embeddings are in the store. BM25 is not stored: `load_retriever()` rebuilds it
from the chunk files in milliseconds and fuses it with the stored embeddings, for one report or
several. The embedding model runs through OpenRouter by default (configs/models.yaml); with a local
model, Ollama has to be running.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import threading
import time
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from esg import llm, paths
from esg.extraction import charts, pdf_tables, tables, values
from esg.extraction.kpi import ollama_running, read_elements
from esg.extraction.mapper import pdf_of
from esg.indexing import chunks as chunking
from esg.indexing import rerank, retrieval
from esg.indexing.chunks import Chunk, chunk_elements
from esg.parsing.clean import OUT_DIR as CLEAN_DIR
from esg.parsing.parse import select_docs, write_atomic
from esg.stages import code_fingerprint, each_document, only_run

OUT_DIR = paths.CHUNKS
INDEX_DIR = paths.INDEX
# ChromaDB shares one client a folder, and is not ready while another thread makes it: questions
# that come at once when the app has just started open it one after another
OPENING = threading.Lock()
COLLECTION = "chunks"  # one collection per embedding model: "chunks", "chunks__<model>"


def collection_name(model: str) -> str:
    """The Chroma collection of an embedding model's vectors (models differ in dimensions)."""
    if model == "embeddinggemma-2:740m":  # the first model keeps the collection it filled
        return COLLECTION
    return COLLECTION + "__" + re.sub(r"[^a-zA-Z0-9_-]", "_", model)[:50].strip("_-")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs(doc_id: str, clean_dir: Path = CLEAN_DIR) -> dict[str, str]:
    """Fingerprints of everything the chunks and their embeddings depend on: the clean report,
    the settings, and the code that writes chunks, including the table reader that writes each
    table row (E29 found rows written before a change to it)."""
    settings = json.dumps(retrieval.SETTINGS, sort_keys=True).encode()
    return {
        "clean": sha256(clean_dir / f"{doc_id}.jsonl"),
        "settings": hashlib.sha256(settings).hexdigest(),
        "code": code_fingerprint(chunking, tables, pdf_tables, values, charts),
    }


def store(index_dir: Path = INDEX_DIR) -> Any:
    """The persistent ChromaDB collection of every report's chunk embeddings."""
    import chromadb  # the `index` dependency group

    name = collection_name(retrieval.SETTINGS["embedding_model"])
    with OPENING:
        client = chromadb.PersistentClient(
            path=str(index_dir / "chroma"), settings=chromadb.Settings(anonymized_telemetry=False)
        )
        return client.get_or_create_collection(name, metadata={"hnsw:space": "cosine"})


def reopen() -> None:
    """Forget the open store, so the next `store` reads it from disk. ChromaDB keeps one client a
    folder with the vectors it read, and does not see what another process, such as a build, has
    written since."""
    if "chromadb" not in sys.modules:  # nothing opened it yet
        return
    from chromadb.api.shared_system_client import SharedSystemClient

    with OPENING:
        SharedSystemClient.clear_system_cache()


def is_stored(collection: Any, doc_id: str) -> bool:
    return bool(collection.get(where={"doc_id": doc_id}, limit=1, include=[])["ids"])


def is_up_to_date(doc_id: str, out_dir: Path, collection: Any, clean_dir: Path = CLEAN_DIR) -> bool:
    meta = out_dir / f"{doc_id}.meta.json"
    if not meta.exists() or not (out_dir / f"{doc_id}.jsonl").exists():
        return False
    same = json.loads(meta.read_text(encoding="utf-8"))["inputs"] == inputs(doc_id, clean_dir)
    return same and is_stored(collection, doc_id)


def index_report(
    doc_id: str, collection: Any, clean_dir: Path = CLEAN_DIR
) -> tuple[list[Chunk], dict[str, Any]]:
    """Chunk one report, replace its embeddings in the store, and return the chunks and meta."""
    start = time.perf_counter()
    settings = retrieval.SETTINGS
    found = chunk_elements(
        read_elements(doc_id, clean_dir),
        settings["chunking"],
        tables=settings["tables"],
        pdf_path=pdf_of(doc_id),
    )
    _, embed_documents = retrieval.ollama_embed(settings["embedding_model"])
    vectors = embed_documents([c.text for c in found])
    collection.delete(where={"doc_id": doc_id})  # a changed report leaves no stale chunks
    if found:
        collection.add(
            ids=[c.chunk_id for c in found],
            embeddings=vectors,
            documents=[c.text for c in found],
            metadatas=[
                {
                    "doc_id": doc_id,
                    "page": c.pages[0] if c.pages else 0,
                    "row": -1 if c.row is None else c.row,
                }
                for c in found
            ],
        )
    meta = {
        "doc_id": doc_id,
        "inputs": inputs(doc_id, clean_dir),
        "settings": settings,
        "n_chunks": len(found),
        "n_table_rows": sum(c.row is not None for c in found),
        "seconds": round(time.perf_counter() - start, 1),
    }
    return found, meta


def write_outputs(doc_id: str, found: list[Chunk], meta: dict, out_dir: Path = OUT_DIR) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = "".join(json.dumps(asdict(c), ensure_ascii=False) + "\n" for c in found)
    write_atomic(out_dir / f"{doc_id}.jsonl", lines)
    write_atomic(out_dir / f"{doc_id}.meta.json", json.dumps(meta, indent=2) + "\n")  # last


def read_chunks(doc_id: str, chunk_dir: Path = OUT_DIR) -> list[Chunk]:
    out = []
    with (chunk_dir / f"{doc_id}.jsonl").open(encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            raw = json.loads(line)
            raw["pages"] = tuple(raw["pages"])
            raw["element_ids"] = tuple(raw["element_ids"])
            raw["boxes"] = tuple((page, tuple(bbox)) for page, bbox in raw["boxes"])
            out.append(Chunk(**raw))
    return out


def load_chunks(doc_ids: Sequence[str], chunk_dir: Path = OUT_DIR) -> list[Chunk]:
    """The chunks of the indexed reports among `doc_ids`."""
    return [
        c for d in doc_ids if (chunk_dir / f"{d}.jsonl").exists() for c in read_chunks(d, chunk_dir)
    ]


class StoredEmbeddingRetriever:
    """Searches the stored embeddings of some reports (ChromaDB filtered by doc_id)."""

    def __init__(self, collection: Any, doc_ids: Sequence[str], model: str) -> None:
        self.collection = collection
        self.doc_ids = list(doc_ids)
        self.where = {"doc_id": {"$in": self.doc_ids}}
        self.size = len(collection.get(where=self.where, include=[])["ids"])
        self.embed_query = retrieval.ollama_embed(model)[0] if self.size else None

    def embed_one(self, question: str) -> list[float] | None:
        if not self.size or self.embed_query is None:
            return None
        return self.embed_query([question])[0]

    def search_vector(
        self, vector: list[float], k: int, doc_ids: Sequence[str] | None = None
    ) -> list[str]:
        if not self.size:
            return []
        docs = list(doc_ids) if doc_ids is not None else self.doc_ids
        if not docs:
            return []
        where: dict[str, Any] = {"doc_id": docs[0]} if len(docs) == 1 else {"doc_id": {"$in": docs}}
        found = self.collection.query(
            query_embeddings=[vector],
            n_results=min(k, self.size),
            where=where,
        )
        return list(found["ids"][0])

    def search(self, question: str, k: int) -> list[str]:
        vector = self.embed_one(question)
        return self.search_vector(vector, k) if vector is not None else []


class NoChunks:
    def search(self, question: str, k: int) -> list[str]:
        return []


def load_retriever(
    doc_ids: Sequence[str],
    chunk_dir: Path = OUT_DIR,
    index_dir: Path = INDEX_DIR,
    rerank_with: str | None = None,
) -> Any:
    """The chosen retriever over the indexed reports: hybrid (E6/E13b), or over several reports
    the strategy of configs/models.yaml `retrieval_across_reports` (E25: company- and
    year-stratified hybrid with BM25 headers), its first candidates reordered by the reranker of
    `retrieval_rerank` (or `rerank_with`, "none" for none)."""
    found = load_chunks(doc_ids, chunk_dir)
    if not found:
        return NoChunks()
    embedding = StoredEmbeddingRetriever(
        store(index_dir), doc_ids, retrieval.SETTINGS["embedding_model"]
    )
    if retrieval.SETTINGS.get("retriever", "hybrid") == "embedding":
        base: Any = embedding
    elif len(doc_ids) > 1 and retrieval.ACROSS.get("strategy") == "stratified_year":
        base = retrieval.StratifiedHybridRetriever(doc_ids, found, embedding)
    else:
        base = retrieval.HybridRetriever(retrieval.BM25Retriever(found), embedding)
    reranker = rerank.make_reranker(rerank_with or rerank.SETTINGS.get("model"))
    if reranker is None:
        return base
    return rerank.Reranked(base, reranker, found, rerank.SETTINGS.get("pool", rerank.POOL))


def main(
    argv: list[str] | None = None,
    out_dir: Path = OUT_DIR,
    index_dir: Path = INDEX_DIR,
    clean_dir: Path = CLEAN_DIR,
) -> int:
    docs = select_docs(argv)
    collection = store(index_dir)
    todo = [d for d in docs if not is_up_to_date(d, out_dir, collection, clean_dir)]
    for doc_id in sorted(set(docs) - set(todo)):
        print(f"{doc_id}: up to date, skipped")
    local = llm.is_local(retrieval.SETTINGS["embedding_model"])
    if todo and local and not ollama_running():
        print("Ollama is not running: start it with `brew services start ollama`", file=sys.stderr)
        return 1

    def work(doc_id: str) -> None:
        found, meta = index_report(doc_id, collection, clean_dir)
        write_outputs(doc_id, found, meta, out_dir)
        print(
            f"{doc_id}: {meta['n_chunks']} chunks ({meta['n_table_rows']} table rows),"
            f" embedded in {meta['seconds']} s -> {out_dir}"
        )

    with only_run("index"):
        return each_document(todo, work)


if __name__ == "__main__":
    sys.exit(main())
