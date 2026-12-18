"""The one entry point for answering a question, for the app and its API.

A question over one report goes to the Phase 4 chain (esg.qa.answer); one over several reports
goes to the query graph (esg.qa.graph). E17b chose the split: on one report the chain is as
accurate (1.000 / 0.991 against 1.000 / 0.995) and two to three times faster, since the graph
also routes the question; across three reports the graph answers 0.990 / 1.000 where the chain
answers 0.608 / 0.359, in the same time. `qa_graph.use_for: every_question` in
configs/models.yaml sends every question to the graph.

Before that, every question is understood (esg.qa.understand): written in the reports' terms and
standing on its own, or found off topic, which is answered without looking anything up.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from esg.extraction import llm


def uses_graph(doc_ids: Sequence[str], settings: dict[str, Any] | None = None) -> bool:
    settings = settings or llm.model_config("qa_graph")
    return len(doc_ids) > 1 or settings.get("use_for") == "every_question"


def answer(
    question: str,
    doc_ids: Sequence[str],
    chunks: Sequence[Any] | None = None,
    retriever: Any = None,
) -> Any:
    """The answer to `question` over the reports in `doc_ids`, with its citations: an
    esg.qa.answer.Answer, or an esg.qa.graph.GraphAnswer with the facts it read."""
    from esg.indexing.index import load_chunks, load_retriever

    docs = list(doc_ids)
    chunks = chunks if chunks is not None else load_chunks(docs)
    retriever = retriever if retriever is not None else load_retriever(docs)
    if uses_graph(docs):
        from esg.qa import graph

        return graph.answer_question(question, docs, chunks, retriever)
    from esg.qa.answer import answer_question

    return answer_question(question, docs[0], chunks, retriever)


def answer_in_conversation(
    question: str,
    doc_ids: Sequence[str],
    history: Sequence[Any] = (),
    chunks: Sequence[Any] | None = None,
    retriever: Any = None,
) -> tuple[Any, Any]:
    """The question as it was understood (esg.qa.understand.Understood) and its answer.
    `history` holds the conversation's earlier turns (esg.qa.understand.Turn), oldest first."""
    from esg import tracing
    from esg.qa import understand

    with tracing.span("ask", question=question, doc_ids=list(doc_ids), turns=len(history)) as s:
        understood = understand.understand(question, list(history), list(doc_ids))
        if understood.kind == "off_topic":
            out = off_topic(question)
        else:
            out = answer(understood.question, doc_ids, chunks, retriever)
        tracing.outputs(s, {
            "understood_as": understood.question, "kind": understood.kind,
            "answer": out.answer, "found": out.found, "citations": list(out.citations),
        })  # fmt: skip
    return understood, out


def off_topic(question: str) -> Any:
    """The answer to a question outside the reports: what the assistant answers, no sources."""
    from esg.qa.answer import Answer
    from esg.qa.understand import OFF_TOPIC

    return Answer(question, OFF_TOPIC, False, None, None, (), (), "", 0.0)
