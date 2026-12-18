import numpy as np
import pytest

from esg.eval import vectordb as vdb

RNG = np.random.default_rng(7)
IDS = [f"d{n % 3}:section:{n}" for n in range(30)]
DOCS = [f"d{n % 3}" for n in range(30)]
VECTORS = RNG.normal(size=(30, 8)).astype(np.float32)


def test_the_exact_search_keeps_to_the_reports_asked() -> None:
    exact = vdb.Exact(IDS, DOCS, VECTORS)
    found = exact.search(VECTORS[4].tolist(), 5, ["d1"])
    assert found[0] == IDS[4] and all(i.startswith("d1:") for i in found)
    assert len(exact.search(VECTORS[4].tolist(), 50, ["d0", "d2"])) == 20


@pytest.mark.parametrize(
    ("kind", "module"),
    [("chroma", "chromadb"), ("lancedb", "lancedb"), ("qdrant", "qdrant_client")],
)
def test_each_store_finds_what_the_exact_search_finds(kind, module, tmp_path, monkeypatch) -> None:
    pytest.importorskip(module)
    monkeypatch.setattr(vdb, "FOLDER", tmp_path)
    store, seconds, size = vdb.build(kind, IDS, DOCS, VECTORS)
    assert seconds >= 0 and size > 0
    found = vdb.compare({kind: store}, vdb.Exact(IDS, DOCS, VECTORS),
                        [("q", ("d1",)), ("r", ("d0", "d2"))],
                        lambda question: VECTORS[0 if question == "q" else 5].tolist())  # fmt: skip
    assert found[kind]["recall_vs_exact"] == 1.0  # 30 vectors: every store finds them all


def test_a_store_takes_chromas_place_under_the_apps_retrievers(monkeypatch) -> None:
    from esg.indexing import retrieval
    from esg.indexing.chunks import Chunk

    chunks = [Chunk(i, d, "section", f"text {n}", (1,), (f"#/texts/{n}",), ())
              for n, (i, d) in enumerate(zip(IDS, DOCS, strict=True))]  # fmt: skip
    monkeypatch.setattr(
        vdb.index, "load_chunks", lambda scope: [c for c in chunks if c.doc_id in scope]
    )
    exact = vdb.Exact(IDS, DOCS, VECTORS)
    load = vdb.loader(exact, lambda question: VECTORS[4].tolist())
    one = load(["d1"])
    assert isinstance(one, retrieval.HybridRetriever) and one.search("x", 1) == [IDS[4]]
    several = load(["d0", "d1"])
    assert IDS[4] in several.search("x", 10)
