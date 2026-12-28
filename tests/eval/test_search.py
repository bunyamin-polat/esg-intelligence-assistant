import pytest

from esg.eval import search
from esg.indexing import rerank
from esg.indexing.chunks import Chunk

A, B = "amd_fy2025_crr", "micron_fy2025_sr"


def chunk(doc_id: str, n: int, text: str) -> Chunk:
    return Chunk(f"{doc_id}:section:{n}", doc_id, "section", text, (n,), (f"#/texts/{n}",), ())


CHUNKS = [chunk(A, 1, "intro"), chunk(A, 2, "Scope 1 fell 42%"), chunk(B, 1, "Micron water")]
BENCH = search.RetrievalBenchmark.model_validate({
    "name": "tiny", "status": "verified", "scope": [A, B],
    "questions": [
        {"id": "s01", "type": "target", "question": "AMD Scope 1 cut?",
         "paraphrase": "AMD less CO2?", "scope": [A], "key_facts": ["42%"],
         "evidence": [[f"{A} 2 #/texts/2"]]},
    ],
})  # fmt: skip


class Loaded:
    def __init__(self, scope: list[str]) -> None:
        self.scope, self.calls = scope, 0

    def search(self, question: str, k: int) -> list[str]:
        self.calls += 1
        return [c.chunk_id for c in CHUNKS if c.doc_id in self.scope][:k]


class Facts:
    name = "facts"

    def scores(self, question: str, texts: list[str]) -> list[float]:
        return [float("42%" in t) for t in texts]


def test_a_question_is_searched_over_its_scope_or_across_the_set(monkeypatch) -> None:
    monkeypatch.setattr(search.index, "load_chunks", lambda docs: CHUNKS)
    loaded = []

    def load(scope, rerank_with):
        assert rerank_with == "none"  # the first stage alone; rerankers wrap it
        loaded.append(Loaded(scope))
        return loaded[-1]

    rows, _ = search.run(BENCH, ["none"], load=load)
    assert loaded[0].scope == [A] and rows["none"][0]["ranking"][0] == f"{A}:section:1"
    search.run(BENCH, ["none"], across=True, load=load)
    assert loaded[1].scope == [A, B]


def test_rerankers_read_the_same_candidates_and_are_counted_against_none(monkeypatch) -> None:
    monkeypatch.setattr(search.index, "load_chunks", lambda docs: CHUNKS)
    monkeypatch.setattr(rerank, "make_reranker", lambda name: Facts() if name == "facts" else None)
    first = Loaded([A])
    rows, costs = search.run(BENCH, ["none", "facts"], load=lambda scope, rerank_with: first)
    assert first.calls == 1  # searched once, read by both
    assert rows["none"][0]["mrr_at_10"] == 0.5 and rows["facts"][0]["mrr_at_10"] == 1.0
    assert search.against(rows["facts"], rows["none"], "mrr_at_10") == "+1 −0"
    assert set(costs) == {"none", "facts"}
    assert rows["none"][0]["rerank_seconds"] == 0.0 and rows["facts"][0]["rerank_seconds"] >= 0
    assert isinstance(rows["none"][0]["first_seconds"], float)
    rows, _ = search.run(BENCH, ["none"], wording="paraphrase", load=lambda s, rerank_with: first)
    assert rows["none"][0]["id"] == "s01"


def test_a_reranker_is_scored_as_the_app_uses_it(monkeypatch) -> None:
    """Over one report it reads the text alone; across reports, whose passage it is, and every
    company keeps a passage in front."""
    monkeypatch.setattr(search.index, "load_chunks", lambda docs: CHUNKS)
    monkeypatch.setitem(rerank.SETTINGS, "per_company", 1)
    read = []

    class Reads:
        name = "reads"

        def scores(self, question: str, texts: list[str]) -> list[float]:
            read.append(texts)
            return [float("Micron" not in t) for t in texts]

    monkeypatch.setattr(rerank, "make_reranker", lambda name: Reads() if name == "reads" else None)

    def load(scope, rerank_with):
        return Loaded(scope)

    search.run(BENCH, ["reads"], load=load)
    assert read[-1] == ["intro", "Scope 1 fell 42%"]
    rows, _ = search.run(BENCH, ["reads"], across=True, load=load)
    assert read[-1][0] == "AMD FY2025\nintro"
    assert rows["reads"][0]["ranking"][:2] == [f"{A}:section:1", f"{B}:section:1"]


def test_the_pilot_qa_set_becomes_a_scoped_retrieval_set() -> None:
    bench = search.load_set("qa:nvidia_fy2025_sr")
    assert bench.scope == ("nvidia_fy2025_sr",) and len(bench.questions) == 44  # 50 less 6
    q = bench.questions[0]
    assert q.scope == ("nvidia_fy2025_sr",) and q.evidence[0][0].doc_id == "nvidia_fy2025_sr"


def test_the_search_is_sliced_by_question_type() -> None:
    rows = [
        {"type": "table_value", "recall_at_budget": 1.0, "mrr_at_10": 1.0},
        {"type": "table_value", "recall_at_budget": 0.0, "mrr_at_10": 0.5},
        {"type": "narrative", "recall_at_budget": 1.0, "mrr_at_10": 0.25},
    ]
    assert search.slices(rows) == {
        "narrative": "n 1 · R@budget 1.000 · MRR@10 0.250",
        "table_value": "n 2 · R@budget 0.500 · MRR@10 0.750",
    }


def test_app_names_the_reranker_the_app_uses(monkeypatch) -> None:
    monkeypatch.setitem(rerank.SETTINGS, "model", "openrouter:mongodb/rerank-3")
    assert search.app_reranker() == "openrouter:mongodb/rerank-3"


def test_esg25_text_benchmark_loads_and_scores() -> None:
    bench = search.load_benchmark("esg25_text")
    assert len(bench.scope) == 25
    assert len(bench.questions) == 14  # 18 drafted; 4 dropped by the jury check (17.12)
    q0 = bench.questions[0]
    hits = [
        Chunk(
            chunk_id=f"c{i}",
            doc_id=group[0].doc_id,
            strategy="section",
            text=" ".join(q0.key_facts),
            pages=(group[0].page,),
            element_ids=(group[0].element_id,),
            boxes=(),
        )
        for i, group in enumerate(q0.evidence)
    ]
    sc = search.score_ranking(hits, q0)
    assert sc["recall_at_5"] == pytest.approx(1.0)
    assert sc["recall_at_budget"] == pytest.approx(1.0)
    assert sc["full_hit_at_budget"] == pytest.approx(1.0)
    assert sc["mrr_at_10"] == pytest.approx(1.0)
    assert sc["chunks_in_budget"] == len(hits)
