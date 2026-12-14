"""Enriched fixed workflow (`workflow_rich`) and bounded tool-calling agent (`bounded_agent`) for
experiment E26 (Phase 9: workflow vs. agent, no web search, D105).

Both architectures are compiled LangGraph `StateGraph`s using the same model (`qa_graph` in
configs/models.yaml), the same grounded SQLite + passage tools (`esg.qa.tools`), and the exact same
`answer -> verify -> (one retry)` gate as `esg.qa.graph`, returning `GraphAnswer`:

- `workflow_rich`: single fixed routing step (`prompts/qa_router_rich_v1.md`) that can pull KPIs,
  targets, and entities from SQLite in parallel with passage retrieval — zero tool loop.
- `bounded_agent`: iterative tool planner (`prompts/qa_agent_v1.md`) that runs `decide -> tools`
  for at most `max_steps` (default 3) rounds, so step 2's tool call can depend on step 1's result
  (e.g. find the company with the highest Scope 1, then look up that company's net-zero target).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field, create_model

from esg import paths
from esg.extraction import llm
from esg.extraction.schema import load_schema
from esg.indexing.chunks import Chunk
from esg.qa import graph, tools
from esg.qa.answer import AnswerOutput, build_context, cut_off, passages, report_name

Ask = Callable[[str, type[BaseModel], dict[str, Any]], Any]

ROUTER_RICH_PROMPT = "qa_router_rich_v1.md"
AGENT_PROMPT = "qa_agent_v1.md"
MAX_STEPS = 3


class ToolCallSpec(BaseModel):
    """One grounded tool invocation chosen by the bounded agent."""

    tool: Literal["get_kpis", "get_targets", "get_entities", "search_passages"]
    metrics: list[str] = Field(default_factory=list)
    companies: list[str] = Field(default_factory=list)
    years: list[int] = Field(default_factory=list)
    intent: Literal["compare", "trend", "metric"] = "compare"
    topics: list[str] = Field(default_factory=list)
    status: str | None = None
    keyword: str = ""
    search_terms: list[str] = Field(default_factory=list)
    label: str | None = None
    query: str = ""


class AgentStepOutput(BaseModel):
    """One planning step of the bounded agent: either emit tool calls or mark `done=True`."""

    done: bool = False
    calls: list[ToolCallSpec] = Field(default_factory=list)


def rich_route_model(doc_ids: Sequence[str]) -> type[BaseModel]:
    keys = tuple(load_schema().metrics)
    companies = tuple(dict.fromkeys(graph.company(d) for d in doc_ids))
    return create_model(
        "RichRoute",
        intent=(Literal[graph.INTENTS], ...),  # type: ignore[valid-type]
        metrics=(list[Literal[keys]], ...),  # type: ignore[valid-type]
        companies=(list[Literal[companies]], ...),  # type: ignore[valid-type]
        years=(list[int], ...),
        need_targets=(bool, False),
        target_topics=(list[Literal[tools.TARGET_TOPICS]], []),  # type: ignore[valid-type]
        target_status=(Literal[tools.TARGET_STATUSES] | None, None),  # type: ignore[valid-type]
        target_keyword=(str, ""),
        entity_queries=(list[str], []),
    )


def _format_facts(facts: Sequence[graph.Fact]) -> tuple[str, dict[str, str]]:
    if not facts:
        return "(none)", {}
    lines, labels = [], {}
    for n, f in enumerate(facts, start=1):
        label = f"F{n}"
        labels[label] = f.fact_id
        text = f.text if f.text.startswith("[F") else f"[{label}] {f.text}"
        lines.append(text)
    return "\n".join(lines), labels


def _synthesize_and_verify(
    state: dict[str, Any],
    settings: dict[str, Any],
    ask_model: Ask,
) -> dict[str, Any]:
    names = {d: report_name(d) for d in state["doc_ids"]}
    context_text, chunk_labels = passages(state["context"], names)
    facts_text, fact_labels = _format_facts(state["facts"])
    labels = chunk_labels | fact_labels
    feedback = ""
    if state.get("problems"):
        last = state["draft"].answer if state.get("draft") is not None else "(none)"
        feedback = (
            "\n## Your last answer\n\n"
            + last
            + "\n\nFix this: "
            + " ".join(state["problems"])
            + "\n"
        )
    prompt = graph.fill(
        settings["prompt"],
        reports=graph.report_lines(state["doc_ids"]),
        facts=facts_text,
        context=context_text or "(none)",
        question=state["question"],
        feedback=feedback,
    )
    draft = ask_model(prompt, AnswerOutput, settings)
    return {
        "draft": draft,
        "labels": labels,
        "attempts": state.get("attempts", 0) + 1,
        "context_text": facts_text + "\n\n" + context_text,
    }


def _verify_draft(state: dict[str, Any]) -> dict[str, Any]:
    draft = state.get("draft")
    if draft is None:
        return {"problems": ["The answer did not parse as the required JSON object."]}
    problems = []
    cited = [c.strip().strip("[]") for c in draft.citations]
    unknown = [c for c in cited if c not in state["labels"]]
    if unknown:
        problems.append(f"Cite only ids from the facts and passages, not {', '.join(unknown)}.")
    if draft.found and not cited:
        problems.append("Cite the facts and passages the answer uses.")
    if cut_off(draft.answer):
        problems.append("Your answer stops mid-sentence: give the whole answer.")
    missing = []
    if draft.found:
        source = graph.report_lines(state["doc_ids"]) + "\n" + state["context_text"]
        missing = graph.unsupported(draft.answer, source, state["question"])
    if missing:
        problems.append(
            "These numbers are in neither the facts nor the passages: "
            f"{', '.join(missing)}. Write numbers exactly as the facts write"
            " them and do not calculate."
        )
    return {"problems": problems}


def _to_graph_answer(
    question: str,
    docs: list[str],
    state: dict[str, Any],
    seconds: float,
    route_meta: dict[str, Any],
) -> graph.GraphAnswer:
    sources: dict[str, Any] = {c.chunk_id: c for c in state.get("context", ())}
    sources |= {f.fact_id: f for f in state.get("facts", ())}
    draft = state.get("draft")
    ids = tuple(sources)
    if draft is None:
        return graph.GraphAnswer(
            question,
            "",
            False,
            None,
            None,
            (),
            ids,
            state.get("context_text", ""),
            seconds,
            valid=False,
            route=route_meta,
            attempts=state.get("attempts", 0),
            sources=sources,
        )
    labels = state.get("labels", {})
    cited = [labels.get(c.strip().strip("[]")) for c in draft.citations]
    source = graph.report_lines(docs) + "\n" + state.get("context_text", "")
    missing = graph.unsupported(draft.answer, source, question) if draft.found else []
    return graph.GraphAnswer(
        question=question,
        answer=draft.answer,
        found=draft.found,
        value=draft.value,
        unit=draft.unit,
        citations=tuple(dict.fromkeys(c for c in cited if c)),
        context=ids,
        context_text=state.get("context_text", ""),
        seconds=seconds,
        route=route_meta,
        verified=not state.get("problems"),
        unverified=tuple(missing),
        attempts=state.get("attempts", 0),
        sources=sources,
    )


# --- Candidate B: Enriched fixed workflow (`workflow_rich`) -----------------------------------


class RichState(TypedDict, total=False):
    question: str
    doc_ids: list[str]
    route: dict[str, Any]
    context: list[Chunk]
    facts: list[graph.Fact]
    labels: dict[str, str]
    context_text: str
    draft: AnswerOutput | None
    attempts: int
    problems: list[str]


def build_workflow_rich(
    chunks: Sequence[Chunk],
    retriever: Any,
    db_path: Path = paths.DB,
    settings: dict[str, Any] | None = None,
    ask: Ask | None = None,
) -> Any:
    settings = settings or graph.config()
    ask_model = ask or llm.ask

    def route(state: RichState) -> RichState:
        prompt = graph.fill(
            ROUTER_RICH_PROMPT,
            reports=graph.report_lines(state["doc_ids"]),
            metrics=graph.metric_lines(),
            question=state["question"],
        )
        out = ask_model(prompt, rich_route_model(state["doc_ids"]), settings)
        decided = out.model_dump() if out is not None else {}
        return {"route": decided}

    def retrieve(state: RichState) -> RichState:
        context = build_context(
            state["question"], chunks, retriever, "retrieved", settings["budget_words"]
        )
        return {"context": context}

    def facts(state: RichState) -> RichState:
        r = state.get("route") or {}
        found: list[graph.Fact] = []
        if r.get("metrics"):
            found.extend(
                tools.query_kpis(
                    state["doc_ids"],
                    r["metrics"],
                    companies=r.get("companies"),
                    years=r.get("years"),
                    intent=r.get("intent", "compare"),
                    db_path=db_path,
                )
            )
        if r.get("need_targets"):
            found.extend(
                tools.query_targets(
                    state["doc_ids"],
                    companies=r.get("companies"),
                    topics=r.get("target_topics") or None,
                    status=r.get("target_status"),
                    keyword=r.get("target_keyword") or None,
                    db_path=db_path,
                )
            )
        if r.get("entity_queries"):
            found.extend(
                tools.query_entities(
                    state["doc_ids"],
                    r["entity_queries"],
                    companies=r.get("companies"),
                    db_path=db_path,
                )
            )
        return {"facts": found, "attempts": 0, "problems": []}

    def answer(state: RichState) -> RichState:
        return _synthesize_and_verify(state, settings, ask_model)  # type: ignore[return-value]

    def verify(state: RichState) -> RichState:
        return _verify_draft(state)  # type: ignore[return-value]

    def next_step(state: RichState) -> str:
        return "answer" if state["problems"] and state["attempts"] <= settings["retries"] else END

    g = StateGraph(RichState)
    g.add_node("route", route)
    g.add_node("retrieve", retrieve)
    g.add_node("facts", facts)
    g.add_node("answer", answer)
    g.add_node("verify", verify)
    g.add_edge(START, "route")
    g.add_edge(START, "retrieve")
    g.add_edge("route", "facts")
    g.add_edge(["facts", "retrieve"], "answer")
    g.add_edge("answer", "verify")
    g.add_conditional_edges("verify", next_step, {"answer": "answer", END: END})
    return g.compile()


def answer_workflow_rich(
    question: str,
    doc_ids: str | Sequence[str],
    chunks: Sequence[Chunk],
    retriever: Any,
    db_path: Path = paths.DB,
    settings: dict[str, Any] | None = None,
    ask: Ask | None = None,
) -> graph.GraphAnswer:
    docs = [doc_ids] if isinstance(doc_ids, str) else list(doc_ids)
    start = time.perf_counter()
    compiled = build_workflow_rich(chunks, retriever, db_path, settings, ask)
    state = compiled.invoke({"question": question, "doc_ids": docs})
    seconds = round(time.perf_counter() - start, 1)
    route_meta = (state.get("route") or {}) | {"system": "workflow_rich", "tool_steps": 1}
    return _to_graph_answer(question, docs, state, seconds, route_meta)


# --- Candidate C: Bounded tool-calling LangGraph agent (`bounded_agent`) ----------------------


class AgentState(TypedDict, total=False):
    question: str
    doc_ids: list[str]
    step: int
    pending_calls: list[dict[str, Any]]
    trace: list[dict[str, Any]]
    facts: list[graph.Fact]
    context: list[Chunk]
    done: bool
    labels: dict[str, str]
    context_text: str
    draft: AnswerOutput | None
    attempts: int
    problems: list[str]


def _observations_text(
    facts: Sequence[graph.Fact], context: Sequence[Chunk], docs: Sequence[str]
) -> str:
    parts = []
    if facts:
        parts.append("Structured facts:\n" + "\n".join(f"- {f.text}" for f in facts[:40]))
    if context:
        names = {d: report_name(d) for d in docs}
        ctx_text, _ = passages(context[:8], names)
        parts.append("Retrieved passages:\n" + ctx_text[:3500])
    return "\n\n".join(parts) if parts else "(none yet)"


def _execute_call(
    call: dict[str, Any],
    doc_ids: Sequence[str],
    chunks: Sequence[Chunk],
    retriever: Any,
    db_path: Path,
    valid_metrics: set[str],
    valid_companies: set[str],
) -> tuple[list[graph.Fact], list[Chunk]]:
    tool_name = call.get("tool")
    companies = [c.lower() for c in (call.get("companies") or []) if c.lower() in valid_companies]
    if tool_name == "get_kpis":
        metrics = [m for m in (call.get("metrics") or []) if m in valid_metrics]
        facts = tools.query_kpis(
            doc_ids,
            metrics,
            companies=companies or None,
            years=call.get("years") or None,
            intent=call.get("intent", "compare"),
            db_path=db_path,
        )
        return facts, []
    if tool_name == "get_targets":
        topics = [t for t in (call.get("topics") or []) if t in tools.TARGET_TOPICS]
        status = call.get("status") if call.get("status") in tools.TARGET_STATUSES else None
        facts = tools.query_targets(
            doc_ids,
            companies=companies or None,
            topics=topics or None,
            status=status,
            keyword=(call.get("keyword") or "").strip() or None,
            db_path=db_path,
        )
        return facts, []
    if tool_name == "get_entities":
        terms = [t.strip() for t in (call.get("search_terms") or []) if t and t.strip()]
        label = call.get("label") if call.get("label") in tools.ENTITY_LABELS else None
        facts = tools.query_entities(
            doc_ids,
            terms,
            label=label,
            companies=companies or None,
            db_path=db_path,
        )
        return facts, []
    if tool_name == "search_passages":
        q = (call.get("query") or "").strip()
        if not q:
            return [], []
        found = tools.query_passages(
            q, doc_ids, chunks, retriever, companies=companies or None, budget_words=900
        )
        return [], found
    return [], []


def build_bounded_agent(
    chunks: Sequence[Chunk],
    retriever: Any,
    db_path: Path = paths.DB,
    settings: dict[str, Any] | None = None,
    ask: Ask | None = None,
    max_steps: int = MAX_STEPS,
) -> Any:
    settings = settings or graph.config()
    # Pin planner to DeepInfra/Wafer with thinking off (E21, D106): unpinned reasoning providers
    # looped to num_predict on short JSON tool-planning calls
    planner_cfg = settings | {
        "providers": ["deepinfra/fp8", "wafer/fp8"],
        "reasoning_effort": "none",
        "num_predict": 1024,
    }
    ask_model = ask or llm.ask
    valid_metrics = set(load_schema().metrics)

    def decide(state: AgentState) -> AgentState:
        step = state.get("step", 0) + 1
        prompt = graph.fill(
            AGENT_PROMPT,
            max_steps=str(max_steps),
            step=str(step),
            reports=graph.report_lines(state["doc_ids"]),
            metrics=graph.metric_lines(),
            question=state["question"],
            observations=_observations_text(
                state.get("facts", ()), state.get("context", ()), state["doc_ids"]
            ),
        )
        out = ask_model(prompt, AgentStepOutput, planner_cfg)
        if out is None or out.done or not out.calls:
            return {"done": True, "pending_calls": [], "step": step - 1}
        return {
            "done": False,
            "pending_calls": [c.model_dump() for c in out.calls[:4]],
            "step": step,
        }

    def run_tools(state: AgentState) -> AgentState:
        valid_companies = {graph.company(d).lower() for d in state["doc_ids"]}
        facts = list(state.get("facts", ()))
        seen_facts = {f.fact_id for f in facts}
        context = list(state.get("context", ()))
        seen_chunks = {c.chunk_id for c in context}
        trace = list(state.get("trace", ()))

        for call in state.get("pending_calls", ()):
            new_facts, new_chunks = _execute_call(
                call, state["doc_ids"], chunks, retriever, db_path, valid_metrics, valid_companies
            )
            added_f = 0
            for f in new_facts:
                if f.fact_id not in seen_facts:
                    seen_facts.add(f.fact_id)
                    facts.append(f)
                    added_f += 1
            added_c = 0
            for c in new_chunks:
                if c.chunk_id not in seen_chunks:
                    seen_chunks.add(c.chunk_id)
                    context.append(c)
                    added_c += 1
            trace.append(
                {
                    "step": state["step"],
                    "tool": call.get("tool"),
                    "added_facts": added_f,
                    "added_chunks": added_c,
                }
            )
        return {"facts": facts, "context": context, "trace": trace, "pending_calls": []}

    def after_decide(state: AgentState) -> str:
        if state.get("done") or not state.get("pending_calls"):
            return "answer"
        return "run_tools"

    def after_tools(state: AgentState) -> str:
        return "answer" if state.get("step", 0) >= max_steps else "decide"

    def answer(state: AgentState) -> AgentState:
        return _synthesize_and_verify(state, settings, ask_model)  # type: ignore[return-value]

    def verify(state: AgentState) -> AgentState:
        return _verify_draft(state)  # type: ignore[return-value]

    def next_step(state: AgentState) -> str:
        return "answer" if state["problems"] and state["attempts"] <= settings["retries"] else END

    g = StateGraph(AgentState)
    g.add_node("decide", decide)
    g.add_node("run_tools", run_tools)
    g.add_node("answer", answer)
    g.add_node("verify", verify)
    g.add_edge(START, "decide")
    g.add_conditional_edges("decide", after_decide, {"run_tools": "run_tools", "answer": "answer"})
    g.add_conditional_edges("run_tools", after_tools, {"decide": "decide", "answer": "answer"})
    g.add_edge("answer", "verify")
    g.add_conditional_edges("verify", next_step, {"answer": "answer", END: END})
    return g.compile()


def answer_agent(
    question: str,
    doc_ids: str | Sequence[str],
    chunks: Sequence[Chunk],
    retriever: Any,
    db_path: Path = paths.DB,
    settings: dict[str, Any] | None = None,
    ask: Ask | None = None,
    max_steps: int = MAX_STEPS,
) -> graph.GraphAnswer:
    docs = [doc_ids] if isinstance(doc_ids, str) else list(doc_ids)
    start = time.perf_counter()
    compiled = build_bounded_agent(chunks, retriever, db_path, settings, ask, max_steps=max_steps)
    state = compiled.invoke(
        {
            "question": question,
            "doc_ids": docs,
            "step": 0,
            "facts": [],
            "context": [],
            "trace": [],
            "attempts": 0,
            "problems": [],
        }
    )
    seconds = round(time.perf_counter() - start, 1)
    trace = state.get("trace", [])
    route_meta = {
        "system": "bounded_agent",
        "tool_steps": state.get("step", 0),
        "tool_calls": len(trace),
        "trace": trace,
    }
    return _to_graph_answer(question, docs, state, seconds, route_meta)
