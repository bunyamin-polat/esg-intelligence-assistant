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

Over several reports the reranker also reads whose passage it is ("NVIDIA FY2025"), which a passage
seldom says, and the best passage of each company, or of each year of it a question names, goes in
front of the rest (`per_company`, E41): by score alone one company's passages could fill the
answering model's budget, and the answer then said that the other's report has nothing.

A reranker that fails (the API is down, a model is missing) leaves the first stage's order: a
question is never lost to it.
"""

from __future__ import annotations

import sys
import time
from collections import Counter
from collections.abc import Sequence
from functools import cache
from typing import Any, Protocol

import httpx

from esg import llm, tracing
from esg.indexing.chunks import Chunk
from esg.indexing.retrieval import doc_metadata, mentioned_years
from esg.ingestion.manifest import display_name

SETTINGS = llm.model_config("retrieval_rerank")
POOL = 30  # candidates read by the reranker, unless the settings say otherwise
PER_COMPANY = 1  # passages of each company put in front, unless the settings say otherwise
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
    """A retriever whose first `pool` results are reordered by a reranker. `chunks` are those of
    the reports searched; with several reports, `per_company` passages of each company lead."""

    def __init__(
        self,
        base: Any,
        reranker: Reranker,
        chunks: Sequence[Chunk],
        pool: int | None = None,
        per_company: int | None = None,
    ) -> None:
        self.base = base
        self.reranker = reranker
        self.pool = SETTINGS.get("pool", POOL) if pool is None else pool
        kept = SETTINGS.get("per_company", PER_COMPANY) if per_company is None else per_company
        self.meta = doc_metadata(list(dict.fromkeys(c.doc_id for c in chunks)))
        across = len(self.meta) > 1
        self.per_company = kept if across else 0
        self.header = {d: self.whose(d) if across else "" for d in self.meta}
        self.doc = {c.chunk_id: c.doc_id for c in chunks}
        self.text = {c.chunk_id: c.text for c in chunks}
        self.seconds = 0.0  # spent reranking, for the evaluation

    def whose(self, doc_id: str) -> str:
        """The line the reranker reads before a passage of a report: "NVIDIA FY2025"."""
        company, year = self.meta[doc_id]
        return f"{display_name(company)} FY{year}\n" if year else f"{display_name(company)}\n"

    def balanced(self, question: str, ranked: list[str]) -> list[str]:
        """The best `per_company` passages of each company, or of each year of it the question
        names, before the others; both keep the reranker's order."""
        years = mentioned_years(question, {y for _, y in self.meta.values() if y is not None})
        seen: Counter[tuple[str, int | None]] = Counter()
        first, rest = [], []
        for i in ranked:
            company, year = self.meta[self.doc[i]]
            group = (company, year if year in years else None)
            (first if seen[group] < self.per_company else rest).append(i)
            seen[group] += 1
        return first + rest

    def search(self, question: str, k: int) -> list[str]:
        ids = self.base.search(question, max(k, self.pool))
        head = [i for i in ids[: self.pool] if i in self.text]
        if len(head) < 2:
            return ids[:k]
        start = time.perf_counter()
        with tracing.span("rerank", "RERANKER", model=self.reranker.name, candidates=head) as span:
            try:
                texts = [self.header[self.doc[i]] + self.text[i] for i in head]
                scores = self.reranker.scores(question, texts)
            except Exception as e:  # the first stage's order is still an answer
                print(f"reranker {self.reranker.name} failed, first-stage order kept: {e}",
                      file=sys.stderr)  # fmt: skip
                tracing.outputs(span, {"failed": str(e)})
                return ids[:k]
            finally:
                self.seconds += time.perf_counter() - start
            order = sorted(range(len(head)), key=lambda n: -scores[n])  # stable on ties
            reranked = self.balanced(question, [head[n] for n in order])
            score = dict(zip(head, scores, strict=True))
            tracing.outputs(span, [{"id": i, "score": score[i]} for i in reranked])
        rest = [i for i in ids if i not in set(head)]
        return (reranked + rest)[:k]
