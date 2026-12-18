"""Index settings: a collection per embedding model, and the configured retriever."""

from esg.indexing import index, rerank, retrieval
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
    monkeypatch.setitem(rerank.SETTINGS, "model", "none")  # the first stage alone
    monkeypatch.setitem(retrieval.SETTINGS, "retriever", "embedding")
    assert index.load_retriever(["d"]) == "stored embeddings"
    monkeypatch.setitem(retrieval.SETTINGS, "retriever", "hybrid")
    assert isinstance(index.load_retriever(["d"]), retrieval.HybridRetriever)


def test_a_lighter_bm25_lets_the_embeddings_lead() -> None:
    bm25, embeddings = ["a", "b", "c"], ["c", "b", "a"]
    assert retrieval.rrf([bm25, embeddings])[2] == "b"  # equal weights: a and c tie above b
    assert retrieval.rrf([bm25, embeddings], weights=[0.25, 1.0])[0] == "c"
    assert retrieval.rrf([bm25, embeddings], weights=[1.0, 0.25])[0] == "a"


def test_several_reports_are_searched_as_the_config_says(monkeypatch) -> None:
    chunks = [Chunk(f"{d}:section:0", d, "section", "text", (1,), ("#/texts/1",), ())
              for d in ("nvidia_fy2025_sr", "amazon_fy2025_sr")]  # fmt: skip
    monkeypatch.setattr(index, "load_chunks", lambda doc_ids, chunk_dir: chunks)
    monkeypatch.setattr(index, "store", lambda index_dir: None)
    monkeypatch.setattr(index, "StoredEmbeddingRetriever", lambda *args: None)
    monkeypatch.setitem(retrieval.SETTINGS, "retriever", "hybrid")
    monkeypatch.setitem(rerank.SETTINGS, "model", "none")  # the first stage alone
    docs = ["nvidia_fy2025_sr", "amazon_fy2025_sr"]
    monkeypatch.setitem(retrieval.ACROSS, "strategy", "stratified_year")
    assert isinstance(index.load_retriever(docs), retrieval.StratifiedHybridRetriever)
    monkeypatch.setitem(retrieval.ACROSS, "strategy", "hybrid")  # one search over all reports
    assert isinstance(index.load_retriever(docs), retrieval.HybridRetriever)
    monkeypatch.setitem(retrieval.ACROSS, "strategy", "stratified_year")
    assert isinstance(index.load_retriever(docs[:1]), retrieval.HybridRetriever)  # one report


def test_the_multi_report_choice_is_no_part_of_the_index_fingerprint() -> None:
    assert "strategy" not in retrieval.SETTINGS  # read at question time; the index stays valid


def test_a_configured_reranker_reorders_the_search(monkeypatch) -> None:
    chunk = Chunk("d:section:0", "d", "section", "text", (1,), ("#/texts/1",), ())
    monkeypatch.setattr(index, "load_chunks", lambda doc_ids, chunk_dir: [chunk])
    monkeypatch.setattr(index, "store", lambda index_dir: None)
    monkeypatch.setattr(index, "StoredEmbeddingRetriever", lambda *args: None)
    monkeypatch.setitem(retrieval.SETTINGS, "retriever", "hybrid")
    monkeypatch.setitem(rerank.SETTINGS, "model", "none")
    assert isinstance(index.load_retriever(["d"]), retrieval.HybridRetriever)
    monkeypatch.setitem(rerank.SETTINGS, "model", "openrouter:mongodb/rerank-3")
    searched = index.load_retriever(["d"])
    assert isinstance(searched, rerank.Reranked) and searched.pool == rerank.SETTINGS["pool"]
    assert isinstance(index.load_retriever(["d"], rerank_with="none"), retrieval.HybridRetriever)
    assert "model" not in retrieval.SETTINGS  # read at question time; the index stays valid
