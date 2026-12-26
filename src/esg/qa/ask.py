"""The one entry point for answering a question, for the app and its API.

Every question goes through the flow of esg.qa.flow. It is understood first (esg.qa.understand):
written in the reports' terms and standing on its own, or found off topic, which is answered without
looking anything up. The query graph (esg.qa.graph) then answers it, over one report or several,
from the values and targets of the database and the passages a search finds; a question over one
report for which the database has nothing is answered from the passages alone (esg.qa.answer).
Until E35 every question over one report was, and 18% of the answers were marked for a change the
model had worked out itself.
"""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable, Iterator, Sequence
from typing import Any


def answer_in_conversation(
    question: str,
    doc_ids: Sequence[str],
    history: Sequence[Any] = (),
    chunks: Sequence[Any] | None = None,
    retriever: Any = None,
    on_step: Callable[[str], None] | None = None,
    conversation_id: str | None = None,
) -> tuple[Any, Any]:
    """The question as it was understood (esg.qa.understand.Understood) and its answer, through
    the one graph of esg.qa.flow. `history` holds the conversation's earlier turns
    (esg.qa.understand.Turn), oldest first; `on_step` hears each step's name as it ends. With a
    `conversation_id` the server keeps the conversation (esg.qa.memory)."""
    from esg import tracing
    from esg.indexing.index import load_chunks, load_retriever
    from esg.qa import flow

    docs = list(doc_ids)
    chunks = chunks if chunks is not None else load_chunks(docs)
    retriever = retriever if retriever is not None else load_retriever(docs)
    with tracing.span("ask", question=question, doc_ids=docs, turns=len(history)) as s:
        tracing.session(conversation_id)
        understood, out = flow.run(
            question, docs, history, chunks, retriever, on_step, conversation_id
        )
        tracing.outputs(s, {
            "understood_as": understood.question, "kind": understood.kind,
            "answer": out.answer, "found": out.found, "citations": list(out.citations),
        })  # fmt: skip
    return understood, out


def stream_in_conversation(
    question: str,
    doc_ids: Sequence[str],
    history: Sequence[Any] = (),
    chunks: Sequence[Any] | None = None,
    retriever: Any = None,
    conversation_id: str | None = None,
) -> Iterator[tuple[str, Any]]:
    """("step", name) as each step ends, then ("done", (understood, answer)) or ("error", e).
    The question runs in one thread of its own, so a trace keeps its steps together however the
    caller reads the events."""
    events: queue.Queue[tuple[str, Any]] = queue.Queue()

    def work() -> None:
        try:
            found = answer_in_conversation(
                question,
                doc_ids,
                history,
                chunks,
                retriever,
                on_step=lambda step: events.put(("step", step)),
                conversation_id=conversation_id,
            )
            events.put(("done", found))
        except Exception as e:  # reported to the caller, which tells the browser
            events.put(("error", e))  # fmt: skip

    threading.Thread(target=work, daemon=True).start()
    while True:
        kind, value = events.get()
        yield kind, value
        if kind != "step":
            return


def off_topic(question: str) -> Any:
    """The answer to a question outside the reports: what the assistant answers, no sources."""
    from esg.qa.answer import Answer
    from esg.qa.understand import OFF_TOPIC

    return Answer(question, OFF_TOPIC, False, None, None, (), (), "", 0.0)
