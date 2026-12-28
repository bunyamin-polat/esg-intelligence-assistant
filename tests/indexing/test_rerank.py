import httpx
import pytest

from esg import llm
from esg.indexing import rerank
from esg.indexing.chunks import Chunk


def chunk(n: int, text: str) -> Chunk:
    return Chunk(f"d:section:{n}", "d", "section", text, (n,), (f"#/texts/{n}",), ())


CHUNKS = [chunk(n, text) for n, text in enumerate(["intro", "scope 2 market", "scope 1", "water"])]


class Base:
    def search(self, question: str, k: int) -> list[str]:
        return [c.chunk_id for c in CHUNKS][:k]


class ByWord:
    name = "fake"

    def scores(self, question: str, texts: list[str]) -> list[float]:
        return [sum(w in t for w in question.split()) for t in texts]


def test_the_pool_is_reordered_and_the_rest_keeps_its_place() -> None:
    searched = rerank.Reranked(Base(), ByWord(), CHUNKS, pool=3)
    assert searched.search("scope 2 market", 4) == [
        "d:section:1",  # holds all three words
        "d:section:2",
        "d:section:0",
        "d:section:3",  # beyond the pool
    ]
    assert searched.search("scope 2 market", 1) == ["d:section:1"]


def test_a_failing_reranker_leaves_the_first_order() -> None:
    class Down:
        name = "down"

        def scores(self, question, texts):
            raise httpx.ConnectError("no network")

    searched = rerank.Reranked(Base(), Down(), CHUNKS, pool=3)
    assert searched.search("scope 2", 2) == ["d:section:0", "d:section:1"]


def test_the_api_reranker_reads_scores_by_index_and_counts_the_cost(monkeypatch) -> None:
    monkeypatch.setattr(llm, "secret", lambda name: "key")
    sent = {}

    def post(url, headers, json, timeout):
        sent.update(url=url, body=json)
        data = {
            "results": [
                {"index": 1, "relevance_score": 0.9},
                {"index": 0, "relevance_score": 0.2},
            ],
            "usage": {"total_tokens": 40, "cost": 0.000002},
        }
        return httpx.Response(200, json=data, request=httpx.Request("POST", url))

    llm.USAGE.clear()
    found = rerank.ApiReranker("mongodb/rerank-3", post=post).scores("q", ["a", "b"])
    assert found == [0.2, 0.9]
    assert sent["url"].endswith("/rerank") and sent["body"]["model"] == "mongodb/rerank-3"
    assert sent["body"]["top_n"] == 2
    assert llm.USAGE["input_tokens"] == 40 and llm.USAGE["cost_usd"] == pytest.approx(0.000002)


def test_reranker_names() -> None:
    assert rerank.make_reranker("none") is None and rerank.make_reranker(None) is None
    assert rerank.make_reranker("openrouter:mongodb/rerank-3").name == "openrouter:mongodb/rerank-3"
    with pytest.raises(ValueError, match="unknown reranker"):
        rerank.make_reranker("cohere")


def of(doc_id: str, n: int, text: str) -> Chunk:
    return Chunk(f"{doc_id}:section:{n}", doc_id, "section", text, (n,), (f"#/texts/{n}",), ())


class Listed:
    """A first stage that gives the chunks as listed."""

    def __init__(self, chunks: list[Chunk]) -> None:
        self.chunks = chunks

    def search(self, question: str, k: int) -> list[str]:
        return [c.chunk_id for c in self.chunks][:k]


class ByNumber:
    """Scores a passage by the number it ends with, and keeps what it was given to read."""

    name = "fake"

    def scores(self, question: str, texts: list[str]) -> list[float]:
        self.read = texts
        return [float(t.split()[-1]) for t in texts]


AMD, NVIDIA, NVIDIA_OLD = "amd_fy2025_crr", "nvidia_fy2025_sr", "nvidia_fy2023_crr"


def test_a_company_the_reranker_scores_low_keeps_its_best_passage_in_front() -> None:
    chunks = [of(AMD, 1, "audits 9"), of(AMD, 2, "audits 8"), of(AMD, 3, "audits 7"),
              of(NVIDIA, 1, "audits 1"), of(NVIDIA, 2, "audits 2")]  # fmt: skip
    searched = rerank.Reranked(Listed(chunks), ByNumber(), chunks, per_company=1)
    assert searched.search("Compare the audits of AMD and NVIDIA", 5) == [
        f"{AMD}:section:1",  # the best of each company, the higher score first
        f"{NVIDIA}:section:2",
        f"{AMD}:section:2",  # then the rest by score
        f"{AMD}:section:3",
        f"{NVIDIA}:section:1",
    ]


def test_each_year_a_question_names_keeps_its_best_passage_in_front() -> None:
    chunks = [of(NVIDIA, 1, "audits 9"), of(NVIDIA, 2, "audits 8"), of(NVIDIA_OLD, 1, "audits 1")]
    searched = rerank.Reranked(Listed(chunks), ByNumber(), chunks, per_company=1)
    named = searched.search("How did NVIDIA's audits change from FY2023 to FY2025?", 2)
    assert named == [f"{NVIDIA}:section:1", f"{NVIDIA_OLD}:section:1"]
    unnamed = searched.search("How does NVIDIA audit its suppliers?", 2)
    assert unnamed == [f"{NVIDIA}:section:1", f"{NVIDIA}:section:2"]  # one company: by score


def test_none_kept_per_company_is_the_rerankers_own_order() -> None:
    chunks = [of(AMD, 1, "audits 9"), of(AMD, 2, "audits 8"), of(NVIDIA, 1, "audits 1")]
    searched = rerank.Reranked(Listed(chunks), ByNumber(), chunks, per_company=0)
    assert searched.search("audits", 2) == [f"{AMD}:section:1", f"{AMD}:section:2"]


def test_over_several_reports_the_reranker_reads_whose_passage_it_is() -> None:
    chunks = [of(AMD, 1, "audits 9"), of(NVIDIA, 1, "audits 1")]
    reader = ByNumber()
    rerank.Reranked(Listed(chunks), reader, chunks).search("audits", 2)
    assert reader.read == ["AMD FY2025\naudits 9", "NVIDIA FY2025\naudits 1"]
    alone = [of(AMD, 1, "audits 9"), of(AMD, 2, "audits 1")]
    rerank.Reranked(Listed(alone), reader, alone).search("audits", 2)
    assert reader.read == ["audits 9", "audits 1"]  # one report: its text alone


def test_a_companys_name_is_read_once_a_report_not_once_a_passage(monkeypatch) -> None:
    """The name comes from a YAML file: read for each of 9,353 passages, it took 25 seconds."""
    asked = []
    monkeypatch.setattr(rerank, "display_name", lambda company: asked.append(company) or company)
    chunks = [of(doc_id, n, f"audits {n}") for doc_id in (AMD, NVIDIA) for n in range(50)]
    rerank.Reranked(Listed(chunks), ByNumber(), chunks).search("audits", 5)
    assert sorted(asked) == ["amd", "nvidia"]
