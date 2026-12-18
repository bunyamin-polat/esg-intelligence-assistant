"""Rerank a search's first candidates by reading the question and each passage together.

The first stage (BM25 and embeddings, `esg.indexing.retrieval`) scores the question and each chunk
apart: fast over every chunk, but blind to whether a passage answers. A reranker is a
cross-encoder: it reads the question with one candidate at a time and scores how well that
passage answers it. Only the first `pool` candidates are read; the rest keep their order behind
them, so the answering model's budget is never short of chunks.

Which reranker, if any, is set in configs/models.yaml `retrieval_rerank` and read at question
time, apart from the index's fingerprint:

- `openrouter:<id>`: a hosted reranker through OpenRouter's rerank API (Voyage, Cohere, Qwen)
- `local:<id>`: a cross-encoder from Hugging Face run on this machine with transformers (the
  Apple GPU when there is one)
- `none`: the first stage's order

A reranker that fails (the API is down, a model is missing) leaves the first stage's order: a
question is never lost to it.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Sequence
from functools import cache
from typing import Any, Protocol

import httpx

from esg import tracing
from esg.extraction import llm
from esg.indexing.chunks import Chunk

SETTINGS = llm.model_config("retrieval_rerank")
POOL = 30  # candidates read by the reranker, unless the settings say otherwise
MAX_TOKENS = 512  # of one question and passage, for a local cross-encoder
TIMEOUT_S = 30


class Reranker(Protocol):
    name: str

    def scores(self, question: str, texts: list[str]) -> list[float]: ...


class ApiReranker:
    """A hosted reranker through OpenRouter's rerank API; its cost goes to the usage ledger."""

    def __init__(self, model: str, post: Any = httpx.post) -> None:
        self.name = f"openrouter:{model}"
        self.model = model
        self.post = post

    def scores(self, question: str, texts: list[str]) -> list[float]:
        reply = self.post(
            f"{llm.OPENROUTER_URL}/rerank",
            headers={"Authorization": f"Bearer {llm.secret('OPENROUTER_API_KEY')}"},
            json={"model": self.model, "query": question, "documents": texts, "top_n": len(texts)},
            timeout=TIMEOUT_S,
        )
        reply.raise_for_status()
        data = reply.json()
        usage = data.get("usage") or {}
        llm.add_usage(
            calls=1,
            input_tokens=usage.get("total_tokens", 0) or 0,
            cost_usd=float(usage.get("cost", 0.0) or 0.0),
        )
        out = [float("-inf")] * len(texts)
        for result in data["results"]:
            out[result["index"]] = float(result["relevance_score"])
        return out


class LocalReranker:
    """A cross-encoder (a sequence classifier over question and passage) run with transformers."""

    def __init__(self, model: str) -> None:
        import torch  # the `parse` dependency group
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self.name = f"local:{model}"
        self.torch = torch
        self.device = "mps" if torch.backends.mps.is_available() else "cpu"
        self.tokenizer = AutoTokenizer.from_pretrained(model)
        self.model = AutoModelForSequenceClassification.from_pretrained(model)
        self.model.to(self.device).eval()

    def scores(self, question: str, texts: list[str]) -> list[float]:
        with self.torch.no_grad():
            batch = self.tokenizer(
                [question] * len(texts), texts, padding=True, truncation=True,
                max_length=MAX_TOKENS, return_tensors="pt",
            ).to(self.device)  # fmt: skip
            return self.model(**batch).logits.view(-1).float().cpu().tolist()


@cache
def make_reranker(name: str | None) -> Reranker | None:
    """The reranker a name in configs/models.yaml stands for, loaded once per process."""
    if not name or name == "none":
        return None
    if name.startswith("openrouter:"):
        return ApiReranker(name.removeprefix("openrouter:"))
    if name.startswith("local:"):
        return LocalReranker(name.removeprefix("local:"))
    raise ValueError(f"unknown reranker {name!r}: use openrouter:<id>, local:<id> or none")


class Reranked:
    """A retriever whose first `pool` results are reordered by a reranker."""

    def __init__(
        self, base: Any, reranker: Reranker, chunks: Sequence[Chunk], pool: int = POOL
    ) -> None:
        self.base = base
        self.reranker = reranker
        self.pool = pool
        self.text = {c.chunk_id: c.text for c in chunks}
        self.seconds = 0.0  # spent reranking, for the evaluation

    def search(self, question: str, k: int) -> list[str]:
        ids = self.base.search(question, max(k, self.pool))
        head = [i for i in ids[: self.pool] if i in self.text]
        if len(head) < 2:
            return ids[:k]
        start = time.perf_counter()
        with tracing.span("rerank", "RERANKER", model=self.reranker.name, candidates=head) as span:
            try:
                scores = self.reranker.scores(question, [self.text[i] for i in head])
            except Exception as e:  # the first stage's order is still an answer
                print(f"reranker {self.reranker.name} failed, first-stage order kept: {e}",
                      file=sys.stderr)  # fmt: skip
                tracing.outputs(span, {"failed": str(e)})
                return ids[:k]
            finally:
                self.seconds += time.perf_counter() - start
            order = sorted(range(len(head)), key=lambda n: -scores[n])  # stable on ties
            reranked = [head[n] for n in order]
            tracing.outputs(span, [{"id": head[n], "score": scores[n]} for n in order])
        rest = [i for i in ids if i not in set(head)]
        return (reranked + rest)[:k]
