"""How a question is answered, as one LangGraph graph.

    understand ─┬─ off topic ──────────────────────────────────────────── off_topic
                ├─ one report ─── retrieve ── answer
                └─ several ────── query_graph ─────────────────────────── package
                                  (route ∥ retrieve → facts → answer → verify, esg.qa.graph)

The question is first understood (esg.qa.understand). Over one report it is answered from the
passages the search finds (esg.qa.answer, the Phase 4 chain as two nodes); over several, the
query graph runs as a subgraph and its final state is packaged as its answer. Running the graph
with `run()` reports each step as it finishes, the query graph's own steps included, so the app
can show the browser what is being done while the question is answered.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from typing import Any

from langgraph.graph import END, START, StateGraph

from esg import paths
from esg.extraction import llm
from esg.qa import answer as chain
from esg.qa import graph as query
from esg.qa import understand as reading

Step = Callable[[str], None]


class Flow(query.State, total=False):
    asked: str  # the question as the user wrote it; `question` is as it was understood
    history: list[Any]  # earlier turns (esg.qa.understand.Turn), oldest first
    kind: str  # "reports" or "off_topic"
    started: float  # when the question was understood, for the query graph's seconds
    result: Any  # the Answer or GraphAnswer


def build(chunks: Sequence[Any], retriever: Any, db_path: Any = paths.DB) -> Any:
    settings = llm.model_config("qa_answer")
    mode = settings["context"]

    def understand(state: Flow) -> Flow:
        found = reading.understand(state["asked"], state.get("history", []), state["doc_ids"])
        return {"question": found.question, "kind": found.kind, "started": time.perf_counter()}

    def way(state: Flow) -> str:
        if state["kind"] == "off_topic":
            return "off_topic"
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

    graph = StateGraph(Flow)
    graph.add_node("understand", understand)
    graph.add_node("off_topic", off_topic)
    graph.add_node("retrieve", retrieve)
    graph.add_node("answer", answer)
    graph.add_node("query_graph", query.build_graph(chunks, retriever, db_path))
    graph.add_node("package", package)
    graph.add_edge(START, "understand")
    graph.add_conditional_edges("understand", way, ["off_topic", "retrieve", "query_graph"])
    graph.add_edge("retrieve", "answer")
    graph.add_edge("query_graph", "package")
    for last in ("off_topic", "answer", "package"):
        graph.add_edge(last, END)
    return graph.compile()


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
) -> tuple[reading.Understood, Any]:
    """The question as understood and its answer; `on_step` hears each step's name as it ends
    ("understand", "retrieve", "route", "facts", "answer", "verify" ...)."""
    flow = build(chunks, retriever)
    state: dict[str, Any] = {}
    inputs = {"asked": question, "doc_ids": list(doc_ids), "history": list(history)}
    for _, update in flow.stream(inputs, stream_mode="updates", subgraphs=True):
        for node, values in update.items():
            if on_step is not None and node not in ("package", "query_graph"):
                on_step(node)
            if values:
                state |= {k: v for k, v in values.items() if k in ("question", "kind", "result")}
    understood = reading.Understood(state.get("question", question), state.get("kind", "reports"))
    return understood, state["result"]
