"""Unit tests for E25 multi-report retrieval and reranking ablation (no network calls)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from esg.eval import corpus_retrieval as cr
from esg.indexing.chunks import Chunk
from esg.indexing.retrieval import mentioned_companies, mentioned_years, round_robin


def _chunk(doc_id: str, idx: int, text: str, page: int = 1) -> Chunk:
    return Chunk(
        chunk_id=f"{doc_id}:section:{idx}",
        doc_id=doc_id,
        strategy="section",
        text=text,
        pages=(page,),
        element_ids=(f"#/texts/{idx}",),
        boxes=(),
    )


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


def test_rerank_candidates_reorders_and_appends_omitted() -> None:
    chunks = [
        _chunk("amazon_fy2025_sr", 1, "General overview."),
        _chunk("micron_fy2025_sr", 2, "75% water conservation by CY30."),
        _chunk("amazon_fy2025_sr", 3, "Water positive across data centers by 2030."),
    ]
    meta = {
        "amazon_fy2025_sr": ("amazon", 2025),
        "micron_fy2025_sr": ("micron", 2025),
    }

    def fake_ask(prompt: str, schema: type, cfg: dict) -> cr.RerankOutput:
        assert "[2] (Micron FY2025" in prompt
        assert "[3] (Amazon FY2025" in prompt
        return cr.RerankOutput(ranked=[3, 2, 99, 2])  # duplicate & out-of-range ignored

    ordered = cr.rerank_candidates("Compare water targets", chunks, meta, ask=fake_ask, config={})
    assert [c.chunk_id for c in ordered] == [
        "amazon_fy2025_sr:section:3",
        "micron_fy2025_sr:section:2",
        "amazon_fy2025_sr:section:1",
    ]


def test_esg25_text_benchmark_loads_and_scores() -> None:
    bench = cr.load_benchmark("esg25_text")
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
    sc = cr.score_ranking(hits, q0)
    assert sc["recall_at_5"] == pytest.approx(1.0)
    assert sc["recall_at_budget"] == pytest.approx(1.0)
    assert sc["full_hit_at_budget"] == pytest.approx(1.0)
    assert sc["mrr_at_10"] == pytest.approx(1.0)
    assert SimpleNamespace(**sc).chunks_in_budget == len(hits)
