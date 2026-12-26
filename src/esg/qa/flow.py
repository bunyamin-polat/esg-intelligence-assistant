"""How a question is answered, as one LangGraph graph.

    understand ─┬─ off topic ──────────────────────────────────────────── off_topic ─┐
                ├─ asked before ───────────────────────────────────────────── cached ─┤
                ├─ one report ─── retrieve ── answer ─────────────────────────────────┤ remember
                └─ several ────── query_graph ─────────────────────────── package ────┘
                                  (route ∥ retrieve → facts → answer → verify, esg.qa.graph)

The question is first understood (esg.qa.understand). Over one report it is answered from the
passages the search finds (esg.qa.answer, the Phase 4 chain as two nodes); over several, the
query graph runs as a subgraph and its final state is packaged as its answer. Running the graph
with `run()` reports each step as it finishes, the query graph's own steps included, so the app
can show the browser what is being done while the question is answered.

A question asked before, as understood, over the same reports and with nothing it depends on
changed, gets the answer it got (`cached`, esg.qa.cache); `remember` keeps each new answer.

With a conversation id the graph runs with the checkpointer of esg.qa.memory: `remember` adds
the turn to the conversation's `turns`, and the next question is understood from them.
"""

from __future__ import annotations

import operator
import time
from collections.abc import Callable, Sequence
from typing import Annotated, Any

from langgraph.graph import END, START, StateGraph

from esg import llm, paths
from esg.qa import answer as chain
from esg.qa import cache
from esg.qa import graph as query
from esg.qa import understand as reading

Step = Callable[[str], None]


class Flow(query.State, total=False):
    asked: str  # the question as the user wrote it; `question` is as it was understood
    history: list[Any]  # earlier turns (esg.qa.understand.Turn), oldest first
    kind: str  # "reports" or "off_topic"
    started: float  # when the question was understood, for the query graph's seconds
    result: Any  # the Answer or GraphAnswer
    cached: bool  # the answer was kept from the same question asked before
    fingerprint: str | None  # what the answer depends on, taken before it is written (cache)
    turns: Annotated[list[Any], operator.add]  # the conversation so far, kept by a checkpointer


ANEW = {  # what one question leaves in the state: cleared before the next is answered
    "route": {}, "facts": [], "context": [], "draft": None, "labels": {}, "context_text": "",
    "problems": [], "attempts": 0, "result": None,
}  # fmt: skip


def build(
    chunks: Sequence[Any], retriever: Any, db_path: Any = paths.DB, checkpointer: Any = None
) -> Any:
    settings = llm.model_config("qa_answer")
    mode = settings["context"]

    def understand(state: Flow) -> Flow:
        earlier = state.get("turns") or state.get("history", [])  # the server's, else the browser's
        before = cache.fingerprint(state["doc_ids"]) if cache.wanted() else None
        found = reading.understand(state["asked"], earlier, state["doc_ids"])
        kept = None
        if found.kind == "reports" and before:
            kept = cache.lookup(found.question, state["doc_ids"], print_=before)
        return ANEW | {"question": found.question, "kind": found.kind, "result": kept,
                       "cached": kept is not None, "fingerprint": before,
                       "started": time.perf_counter()}  # fmt: skip

    def way(state: Flow) -> str:
        if state["kind"] == "off_topic":
            return "off_topic"
        if state.get("cached"):
            return "cached"
        return "query_graph" if uses_graph(state["doc_ids"]) else "retrieve"

    def off_topic(state: Flow) -> Flow:
        from esg.qa.ask import off_topic as answer_off_topic

        return {"result": answer_off_topic(state["asked"])}

    def retrieve(state: Flow) -> Flow:
        found = chain.build_context(state["question"], chunks, retriever, mode,
                                    settings["budget_words"])  # fmt: skip
        return {"context": found}

    def answer(state: Flow) -> Flow:
        out = chain.answer_from_context(state["question"], state["doc_ids"], state["context"],
                                        settings, mode)  # fmt: skip
        return {"result": out}

    def package(state: Flow) -> Flow:
        seconds = round(time.perf_counter() - state["started"], 1)
        return {"result": query.package(state["question"], state["doc_ids"], state, seconds)}

    def cached(state: Flow) -> Flow:
        return {}  # the step the app shows; the answer came with the question's understanding

    def remember(state: Flow) -> Flow:
        before = state.get("fingerprint")
        new = state["kind"] == "reports" and not state.get("cached")
        if new and before and cache.fingerprint(state["doc_ids"]) == before:  # no build ended since
            cache.keep(state["question"], state["doc_ids"], state["result"], print_=before)
        # as understood: the next follow-up builds on a question that names what it is about
        turn = reading.Turn(state["question"], state["result"].answer)
        if not state.get("turns") and state.get("history"):  # the browser's turns come first
            return {"turns": [*state["history"], turn]}
        return {"turns": [turn]}

    graph = StateGraph(Flow)
    graph.add_node("understand", understand)
    graph.add_node("off_topic", off_topic)
    graph.add_node("cached", cached)
    graph.add_node("retrieve", retrieve)
    graph.add_node("answer", answer)
    graph.add_node("query_graph", query.build_graph(chunks, retriever, db_path))
    graph.add_node("package", package)
    graph.add_node("remember", remember)
    graph.add_edge(START, "understand")
    graph.add_conditional_edges(
        "understand", way, ["off_topic", "cached", "retrieve", "query_graph"]
    )
    graph.add_edge("retrieve", "answer")
    graph.add_edge("query_graph", "package")
    for last in ("off_topic", "cached", "answer", "package"):
        graph.add_edge(last, "remember")
    graph.add_edge("remember", END)
    return graph.compile(checkpointer=checkpointer)


def uses_graph(doc_ids: Sequence[str]) -> bool:
    from esg.qa.ask import uses_graph as several

    return several(doc_ids)


def run(
    question: str,
    doc_ids: Sequence[str],
    history: Sequence[Any],
    chunks: Sequence[Any],
    retriever: Any,
    on_step: Step | None = None,
    conversation_id: str | None = None,
) -> tuple[reading.Understood, Any]:
    """The question as understood and its answer; `on_step` hears each step's name as it ends
    ("understand", "cached", "retrieve", "route", "facts", "answer", "verify" ...). With a
    conversation id, the conversation's turns are kept by the server (esg.qa.memory)."""
    from esg.qa import memory

    kept = memory.saver() if conversation_id else None
    flow = build(chunks, retriever, checkpointer=kept)
    config = memory.config(conversation_id) if conversation_id else None
    state: dict[str, Any] = {}
    inputs = {"asked": question, "doc_ids": list(doc_ids), "history": list(history)}
    for _, update in flow.stream(inputs, config, stream_mode="updates", subgraphs=True):
        for node, values in update.items():
            if on_step is not None and node not in ("package", "query_graph", "remember"):
                on_step(node)
            if values:
                state |= {k: v for k, v in values.items() if k in ("question", "kind", "result")}
    understood = reading.Understood(state.get("question", question), state.get("kind", "reports"))
    return understood, state["result"]
