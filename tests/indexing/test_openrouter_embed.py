"""Embeddings through OpenRouter: batches in order, and their cost in the usage ledger; the API
client is stubbed."""

from types import SimpleNamespace

from esg.extraction import llm
from esg.indexing import retrieval


def test_texts_are_embedded_in_order_and_their_cost_recorded(monkeypatch) -> None:
    calls = []

    class Embeddings:
        def create(self, model, input):
            calls.append((model, list(input)))
            data = [
                SimpleNamespace(index=i, embedding=[float(len(t))]) for i, t in enumerate(input)
            ]
            return SimpleNamespace(data=list(reversed(data)),
                                   usage=SimpleNamespace(prompt_tokens=10, cost=0.001))  # fmt: skip

    class Client:
        def __init__(self, **kwargs):
            self.embeddings = Embeddings()

    monkeypatch.setattr("openai.OpenAI", Client)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    llm.USAGE.clear()
    query, document = retrieval.ollama_embed("openrouter:qwen/qwen3-embedding-8b")
    texts = [f"text {'x' * i}" for i in range(40)]
    vectors = document(texts)
    assert [v[0] for v in vectors] == [float(len(t)) for t in texts]  # order kept across batches
    assert [len(batch) for _, batch in calls] == [32, 8]
    assert calls[0][0] == "qwen/qwen3-embedding-8b"
    assert llm.usage_metrics()["usage_cost_usd"] == 0.002
