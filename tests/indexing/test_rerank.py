import httpx
import pytest

from esg.extraction import llm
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
