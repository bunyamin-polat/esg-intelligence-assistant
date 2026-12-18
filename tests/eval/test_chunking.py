import json

import pytest

from esg.eval import chunking
from esg.indexing.chunks import Chunk

DOC = "amd_fy2025_crr"


def chunk(strategy: str, n: int, elements: tuple[str, ...], row: int | None = None) -> Chunk:
    return Chunk(f"{DOC}:{strategy}:{n}", DOC, strategy, f"text {strategy} {n}", (1,), elements,
                 (), row)  # fmt: skip


def test_the_cache_embeds_only_texts_it_has_not_seen(tmp_path) -> None:
    cache = chunking.EmbeddingCache(tmp_path / "e.sqlite", "model-a")
    asked = []

    def embed(texts):
        asked.append(list(texts))
        return [[float(len(t))] for t in texts]

    assert cache.embed(["ab", "abc", "ab"], embed) == [[2.0], [3.0], [2.0]]
    assert cache.embed(["abc", "abcd"], embed) == [[3.0], [4.0]]
    assert asked == [["ab", "abc"], ["abcd"]]
    other = chunking.EmbeddingCache(tmp_path / "e.sqlite", "model-b")  # another model's vectors
    assert other.get(["ab"]) == {}


def test_the_cache_takes_the_vectors_of_the_apps_index(tmp_path) -> None:
    class Stored:
        def get(self, include):
            return {"documents": ["row one", "section"], "embeddings": [[1.0, 0.0], [0.0, 1.0]]}

    cache = chunking.EmbeddingCache(tmp_path / "e.sqlite", "m")
    assert cache.prime(Stored()) == 2
    assert cache.embed(["row one"], lambda texts: pytest.fail("embedded again")) == [[1.0, 0.0]]


def test_paragraphs_and_rows_stand_for_their_section_chunks() -> None:
    parents = [
        chunk("section", 0, ("#/texts/1", "#/texts/2", "#/texts/3")),
        chunk("section", 1, ("#/tables/0",), row=2),
        chunk("section", 2, ("#/texts/4",)),
    ]
    children = [
        chunk("element", 0, ("#/texts/2", "#/texts/3")),
        chunk("element", 1, ("#/tables/0",), row=2),
        chunk("element", 2, ("#/texts/4",)),
        chunk("element", 3, ("#/texts/9",)),  # in no section chunk
    ]
    assert chunking.parent_map(children, parents) == {
        f"{DOC}:element:0": f"{DOC}:section:0",
        f"{DOC}:element:1": f"{DOC}:section:1",
        f"{DOC}:element:2": f"{DOC}:section:2",
    }


def test_a_paragraph_stands_for_a_section_of_its_own_report() -> None:
    other = Chunk("micron_fy2025_sr:section:0", "micron_fy2025_sr", "section", "t", (1,),
                  ("#/texts/2",), ())  # fmt: skip
    parents = [other, chunk("section", 0, ("#/texts/2",))]  # the same element id, two reports
    child = chunk("element", 0, ("#/texts/2",))
    assert chunking.parent_map([child], parents) == {child.chunk_id: f"{DOC}:section:0"}


def test_a_section_found_through_several_paragraphs_comes_once() -> None:
    class Children:
        def search(self, question, k):
            return ["c1", "c2", "c3", "c4"][:k]

    found = chunking.ParentRetriever(Children(), {"c1": "p1", "c2": "p1", "c3": "p2", "c4": "p3"})
    assert found.search("q", 2) == ["p1", "p2"]
    assert found.search("q", 5) == ["p1", "p2", "p3"]


def test_a_variant_is_built_as_the_index_stage_builds_the_apps_index(tmp_path, monkeypatch):
    pytest.importorskip("chromadb")
    monkeypatch.setattr(chunking, "EXPERIMENTS", tmp_path)
    made = [chunk("section", 0, ("#/texts/1",)), chunk("section", 1, ("#/tables/0",), row=1)]
    calls = []
    monkeypatch.setattr(chunking, "variant_chunks", lambda doc_id, v: calls.append(v) or made)
    cache = chunking.EmbeddingCache(tmp_path / "e.sqlite", "m")
    folder = chunking.build("section200", [DOC], cache, lambda texts: [[1.0, 0.5]] * len(texts))
    lines = (folder / "chunks" / f"{DOC}.jsonl").read_text().splitlines()
    assert [json.loads(line)["chunk_id"] for line in lines] == [c.chunk_id for c in made]
    chunking.build("section200", [DOC], cache, lambda texts: pytest.fail("built again"))
    assert calls == ["section200"]
    load, chunks_of = chunking.loaders("section200")
    assert [c.chunk_id for c in chunks_of([DOC])] == [c.chunk_id for c in made]
