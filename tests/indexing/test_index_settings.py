"""Index settings: a collection per embedding model, and the configured retriever."""

from esg.indexing import index, retrieval
from esg.indexing.chunks import Chunk


def test_each_embedding_model_gets_its_own_collection() -> None:
    assert index.collection_name("embeddinggemma-2:740m") == "chunks"  # the one already filled
    name = index.collection_name("openrouter:mongodb/voyage-4-large")
    assert name.startswith("chunks__") and "/" not in name and ":" not in name


def test_the_configured_retriever_is_built(monkeypatch, tmp_path) -> None:
    chunk = Chunk("d:section:0", "d", "section", "text", (1,), ("#/texts/1",), ())
    monkeypatch.setattr(index, "load_chunks", lambda doc_ids, chunk_dir: [chunk])
    monkeypatch.setattr(index, "store", lambda index_dir: None)
    monkeypatch.setattr(index, "StoredEmbeddingRetriever", lambda *args: "stored embeddings")
    monkeypatch.setitem(retrieval.SETTINGS, "retriever", "embedding")
    assert index.load_retriever(["d"]) == "stored embeddings"
    monkeypatch.setitem(retrieval.SETTINGS, "retriever", "hybrid")
    assert isinstance(index.load_retriever(["d"]), retrieval.HybridRetriever)
