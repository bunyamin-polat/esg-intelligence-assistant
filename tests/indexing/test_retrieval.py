"""The four retrievers of experiment E6 on a few hand-made chunks; embeddings are faked."""

import pytest

from esg.indexing.chunks import Chunk
from esg.indexing.retrieval import (
    BM25Retriever,
    KeywordRetriever,
    make_retriever,
    mentioned_companies,
    mentioned_years,
    round_robin,
    rrf,
    tokenize,
)


def chunk(n: int, text: str) -> Chunk:
    return Chunk(f"r:element:{n}", "r", "element", text, (1,), (f"#/texts/{n}",), ())


CHUNKS = [
    chunk(0, "Water use in our offices and the water we recycle on site"),
    chunk(1, "Water withdrawal 409,814 m³ in FY25, water consumption 141,772 m³"),
    chunk(2, "Our employees volunteered in local communities"),
    chunk(3, "Scope 1 emissions were 12,952 MT CO2e in FY25"),
]

VOCAB = ["water", "withdraw", "employe", "emiss", "scope", "volunt"]


def fake_embed(texts: list[str]) -> list[list[float]]:
    """A bag of stems over a tiny vocabulary: enough to test the plumbing, not semantics."""
    return [[float(tokenize([t])[0].count(v)) + 0.01 for v in VOCAB] for t in texts]


def test_tokens_are_lowercased_stemmed_and_keep_numbers() -> None:
    [tokens] = tokenize(["The Scope 1 emissions were 12,952 MT in FY25"])
    assert tokens == ["scope", "1", "emiss", "12,952", "mt", "fy25"]


def test_keyword_ranks_by_the_number_of_question_words_a_chunk_holds() -> None:
    ids = KeywordRetriever(CHUNKS).search("How much water did NVIDIA withdraw?", k=2)
    assert ids[0] == "r:element:1"  # "water" and "withdraw"


def test_bm25_weights_rare_words_above_common_ones() -> None:
    ids = BM25Retriever(CHUNKS).search("water withdrawal", k=4)
    assert ids[0] == "r:element:1"
    assert "r:element:2" not in ids  # shares no word with the question


def test_rrf_rewards_chunks_that_both_rankings_put_high() -> None:
    assert rrf([["a", "b", "c"], ["c", "a"]]) == ["a", "c", "b"]


def test_embedding_and_hybrid_retrievers_find_the_nearest_chunk() -> None:
    pytest.importorskip("chromadb")
    for name in ("embedding", "hybrid"):
        retriever = make_retriever(name, CHUNKS, embed=fake_embed)
        assert retriever.search("scope 1 emissions", k=1) == ["r:element:3"], name


def test_an_unknown_retriever_is_an_error() -> None:
    with pytest.raises(ValueError):
        make_retriever("tfidf", CHUNKS)


def test_embedding_retrievers_in_one_process_do_not_share_a_collection() -> None:
    pytest.importorskip("chromadb")
    from esg.indexing.retrieval import EmbeddingRetriever

    first = EmbeddingRetriever(CHUNKS, embed=fake_embed)
    second = EmbeddingRetriever(CHUNKS[:1], embed=fake_embed)
    assert first.collection.name != second.collection.name
    assert second.search("water", k=4) == ["r:element:0"]
    assert EmbeddingRetriever([], embed=fake_embed).search("water", k=4) == []


def test_an_embedding_model_without_prompts_is_an_error() -> None:
    from esg.indexing.retrieval import prompts_of

    assert prompts_of("embeddinggemma-2:740m")[0].startswith("task: search result")
    with pytest.raises(ValueError, match="no prompts for"):
        prompts_of("hf.co/some/model")


def test_stratified_hybrid_balances_companies_and_years_with_one_embedding_call() -> None:
    from esg.indexing.retrieval import StratifiedHybridRetriever

    chunks = [
        Chunk(
            "amazon_fy2022_sr:s:0",
            "amazon_fy2022_sr",
            "s",
            "100,000 electric vans",
            (1,),
            ("#/t/0",),
            (),
        ),
        Chunk(
            "amazon_fy2025_sr:s:0",
            "amazon_fy2025_sr",
            "s",
            "100,000 electric vans 2030",
            (1,),
            ("#/t/1",),
            (),
        ),
        Chunk(
            "amazon_fy2025_sr:s:1",
            "amazon_fy2025_sr",
            "s",
            "electric vans delivery fleet",
            (2,),
            ("#/t/2",),
            (),
        ),
        Chunk(
            "micron_fy2025_sr:s:0",
            "micron_fy2025_sr",
            "s",
            "water conservation 75%",
            (1,),
            ("#/t/3",),
            (),
        ),
    ]

    class FakeEmbedding:
        def __init__(self) -> None:
            self.calls = 0

        def embed_one(self, question: str) -> list[float]:
            self.calls += 1
            return [1.0]

        def search_vector(self, vector: list[float], k: int, doc_ids: list[str]) -> list[str]:
            return [c.chunk_id for c in chunks if c.doc_id in doc_ids][:k]

    emb = FakeEmbedding()
    docs = ["amazon_fy2022_sr", "amazon_fy2025_sr", "micron_fy2025_sr"]
    meta = {
        "amazon_fy2022_sr": ("amazon", 2022),
        "amazon_fy2025_sr": ("amazon", 2025),
        "micron_fy2025_sr": ("micron", 2025),
    }
    ret = StratifiedHybridRetriever(docs, chunks, emb, meta=meta)

    # Multi-company query: both Amazon and Micron appear in top 2, with only 1 embed call
    top = ret.search("Compare Amazon and Micron water and electric vans", k=4)
    assert emb.calls == 1
    assert {cid.split("_")[0] for cid in top[:2]} == {"amazon", "micron"}

    # Multi-year single-company query: both FY2022 and FY2025 appear in top 2
    years = ret.search("Compare Amazon electric vans in FY2022 vs FY2025", k=3)
    assert emb.calls == 2
    assert {cid.split(":")[0] for cid in years[:2]} == {"amazon_fy2022_sr", "amazon_fy2025_sr"}


def test_mentioned_companies_and_years_parse_question_cleanly() -> None:
    companies = ("amazon", "amd", "equinix", "micron", "nvidia")
    q = "Compare NVIDIA and Equinix targets in their FY2022 and FY25 reports."
    assert mentioned_companies(q, companies) == ["equinix", "nvidia"]
    assert mentioned_years(q, {2021, 2022, 2023, 2024, 2025}) == [2022, 2025]

    broad = "Which companies report Scope 1 emissions?"
    assert mentioned_companies(broad, companies) == []


def test_round_robin_interleaves_without_starvation_or_duplicates() -> None:
    a = ["a1", "a2", "a3"]
    b = ["b1", "a2", "b2"]
    c = ["c1"]
    assert round_robin([a, b, c], limit=6) == ["a1", "b1", "c1", "a2", "b2", "a3"]
