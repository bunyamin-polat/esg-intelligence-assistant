"""Answer a question over one report or several with a LangGraph query graph (Phase 6, E17).

    route → facts ─┐
    retrieve ──────┴→ answer → verify → (one retry: answer → verify) → end

- route: the model reads the question and names what it needs from the KPI tables: an intent
  (metric · trend · compare · text), KPI keys, companies and fiscal years; and from the reports'
  targets: their topics and, if the question asks for one, their status. The keys are constrained
  to the schema's, the companies to those in scope, the topics to the summaries' template.
- retrieve: runs beside route, over the reports in scope, as in the Phase 4 chain.
- facts: for a KPI question, code adds facts from SQLite (esg.storage.queries.company_series):
  each value as the report writes it, with its page and table cell, and the changes, conversions
  to a common unit, rankings and sums computed from them. A year or company with no value is
  stated as missing. For a question about targets, the targets each company's newest report lists
  on the topics (esg.storage.queries.company_targets), with level, years, status and pages.
  Router mistakes cost little: the passages are there either way.
- answer: the model answers from the facts and passages, citing them, and is told not to
  calculate. Numbers come from SQLite and code; the model phrases them. A question over one report
  for which the database gives nothing is answered from the passages alone (esg.qa.answer, E35).
- verify: code checks every number in the answer against the facts and passages, and that the
  citations exist. An answer that ranks values of the text written in different units gets them
  back in one unit (E36). On a problem the model answers once more, told what was wrong; if the
  problem stays, the answer is kept and marked unverified, with the numbers not found.

`python -m esg.qa.graph "question" --docs <doc_id> ...` asks one question from the shell.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from typing import Any, Literal, TypedDict

import yaml
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, create_model

from esg import llm, paths
from esg.extraction.schema import load_schema
from esg.indexing.chunks import Chunk
from esg.qa import answer as chain
from esg.qa.answer import (
    Answer,
    AnswerOutput,
    cut_off,
    passages,
    report_name,
    report_period,
)
from esg.qa.verify import in_one_unit, unsupported
from esg.storage.queries import company_series, company_targets, written

INTENTS = ("metric", "trend", "compare", "text")
STATUSES = ("achieved", "on_track", "not_met", "new", "not_stated")  # of a target, as summarized
TARGETS_A_COMPANY = 12  # the most given for one question; more are counted, not listed

Ask = Callable[[str, type[BaseModel], dict[str, Any]], Any]


@dataclass(frozen=True)
class Fact:
    """A value from a KPI table, or one computed from such values, as the model reads it."""

    fact_id: str
    text: str
    doc_id: str = ""  # empty for a fact computed across reports
    element_ids: tuple[str, ...] = ()
    pages: tuple[int, ...] = ()
    row: int | None = None
    boxes: tuple[tuple[int, tuple[float, ...]], ...] = ()  # (page, cell box), to frame it
    # the check flags of the values it states or is computed from: (company, year, warning)
    warnings: tuple[tuple[str, int, str], ...] = ()
    made_of: tuple[str, ...] = ()  # the ids of the values it was computed from


@dataclass
class GraphAnswer:
    question: str
    answer: str
    found: bool
    value: float | None
    unit: str | None
    citations: tuple[str, ...]  # chunk ids and fact ids
    context: tuple[str, ...]  # every chunk and fact id the model read
    context_text: str
    seconds: float
    valid: bool = True
    route: dict[str, Any] = field(default_factory=dict)
    verified: bool = True
    unverified: tuple[str, ...] = ()
    attempts: int = 1
    sources: dict[str, Any] = field(default_factory=dict)  # id -> Chunk or Fact


class State(TypedDict, total=False):
    question: str
    doc_ids: list[str]
    route: dict[str, Any]
    facts: list[Fact]
    context: list[Chunk]
    draft: Any
    labels: dict[str, str]
    context_text: str
    problems: list[str]
    attempts: int
    one_unit: list[str]  # values the first answer ranked, put in one unit by code
    result: Any  # the Answer, when one report's passages alone answer (`from_passages`)


def config() -> dict[str, Any]:
    return llm.model_config("qa_graph")


def company(doc_id: str) -> str:
    return doc_id.split("_")[0]


def label(doc_id: str) -> str:
    """The company's name, from the catalogue or, for an uploaded company, its upload."""
    from esg.ingestion.manifest import display_name

    return display_name(company(doc_id))


def coverage_year(doc_id: str) -> int | None:
    from esg.ingestion.manifest import load_reports

    report = next((r for r in load_reports() if r.doc_id == doc_id), None)
    return report.coverage_fiscal_year if report else None


def number(value: float) -> str:
    """A computed value for the model: separators, at most two decimals."""
    return f"{value:,.0f}" if abs(value) >= 100 or float(value).is_integer() else f"{value:,.2f}"


def with_unit(text: str, unit: str | None) -> str:
    """A value as written with its unit, once: "58%" already holds it."""
    return text if not unit or text.endswith(unit) else f"{text} {unit}"


# --- route ------------------------------------------------------------------------------------


def route_model(doc_ids: Sequence[str]) -> type[BaseModel]:
    keys = tuple(kpis())
    companies = tuple(dict.fromkeys(company(d) for d in doc_ids))
    return create_model(
        "Route",
        intent=(Literal[INTENTS], ...),  # type: ignore[valid-type]
        metrics=(list[Literal[keys]], ...),  # type: ignore[valid-type]
        companies=(list[Literal[companies]], ...),  # type: ignore[valid-type]
        years=(list[int], ...),
        target_topics=(list[Literal[tuple(target_topics())]], ...),  # type: ignore[valid-type]
        target_statuses=(list[Literal[STATUSES]], ...),  # type: ignore[valid-type]
    )


@cache
def target_topics() -> dict[str, str]:
    """The topics targets are listed under (configs/summary.yaml) and what each covers."""
    topics = yaml.safe_load((paths.ROOT / "configs" / "summary.yaml").read_text("utf-8"))["topics"]
    return {key: f"{t['title']} ({t['covers']})" for key, t in topics.items()}


def topic_lines() -> str:
    return "\n".join(f"- {key}: {text}" for key, text in target_topics().items())


def kpis() -> dict[str, str]:
    """The metrics a question can be routed to and their names. One that is only a check, such as
    location-based Scope 2, is answered from the passages."""
    return {key: m.name for key, m in load_schema().metrics.items() if m.role == "kpi"}


def metric_lines() -> str:
    return "\n".join(f"- {key}: {name}" for key, name in kpis().items())


def report_lines(doc_ids: Sequence[str]) -> str:
    return "\n".join(
        f"- {label(d)} ({company(d)}): {report_name(d).split(', ', 1)[-1]}, {report_period(d)}"
        for d in doc_ids
    )


# --- gather -----------------------------------------------------------------------------------


def flagged(key: str, year: int, row: dict[str, Any]) -> tuple[tuple[str, int, str], ...]:
    """A value's check flags in words, each with its company and year."""
    return tuple((label(key), year, text) for text in row.get("warnings") or [])


def cautions(facts: Iterable[Fact]) -> list[str]:
    """What to know about the values behind some facts, each warning once per company with its
    years: "Amazon 2024, 2025: The table does not say whether ..."."""
    years: dict[tuple[str, str], set[int]] = {}
    for fact in facts:
        for who, year, text in fact.warnings:
            years.setdefault((who, text), set()).add(year)
    return [f"{who} {', '.join(map(str, sorted(y)))}: {text}" for (who, text), y in years.items()]


def value_id(metric: str, year: int, row: dict[str, Any]) -> str:
    return f"fact:{row['doc_id']}:{metric}:{year}"


def value_fact(doc_id: str, metric: str, year: int, row: dict[str, Any]) -> Fact:
    name = load_schema().metrics[metric].name
    unit = " ".join((row["unit"] or "").split())
    same_unit = unit.replace(" ", "") == (row["unit_std"] or "").replace(" ", "")
    if same_unit:
        unit = row["unit_std"]
    text = f"{name}, {label(doc_id)} {year}: {with_unit(written(row), unit)}"
    if row["value_std"] is not None and not same_unit:
        text += f" (= {number(row['value_std'])} {row['unit_std']})"
    for warning in row.get("warnings") or []:
        text += f" · caution: {warning[0].lower()}{warning[1:]}"
    text += f" · {report_name(doc_id)}, p. {row['page']}"
    if row["boundary"] != "ghg_protocol":
        text += " · on the company's own boundary"
    for old in row.get("restated") or []:  # an older report stated the year otherwise
        text += (
            f" · restated: {report_name(old['doc_id'])} gave {old['written']} (p. {old['page']})"
        )
    boxes = ((row["page"], tuple(row["bbox"])),) if row.get("bbox") else ()
    return Fact(value_id(metric, year, {"doc_id": doc_id}), text, doc_id, (row["element_id"],),
                (row["page"],), row["row"], boxes, flagged(doc_id, year, row))  # fmt: skip


def change(series: dict[int, dict], a: int, b: int) -> float | None:
    """The change between two years: in percentage points for a share, as the app's pages show
    it, else in % of the first value."""
    start, end = series[a]["value_std"], series[b]["value_std"]
    if start is None or end is None:
        return None
    if series[b]["unit_std"] == "%":
        return end - start
    return (end - start) / abs(start) * 100 if start else None


def change_text(value: float, unit: str | None) -> str:
    return f"{value:+.1f} percentage points" if unit == "%" else f"{value:+.1f}%"


def gather_facts(route: dict[str, Any], doc_ids: Sequence[str], db_path: Path) -> list[Fact]:
    """What the question needs from the database, numbered as the model cites it: KPI values and
    what code computes from them, then targets."""
    facts = kpi_facts(route, doc_ids, db_path) + target_facts(route, doc_ids, db_path)
    return [replace(f, text=f"[F{n}] {f.text}") for n, f in enumerate(facts, start=1)]


def from_passages(doc_ids: Sequence[str], facts: Sequence[Fact]) -> bool:
    """Whether a question is answered from passages alone (esg.qa.answer): it is about one report
    and the database gives nothing for it. The passages may still hold a value the KPI tables do
    not, and that prompt lets the model work out a change the question asks for (E35)."""
    return len(doc_ids) == 1 and all(f.fact_id.startswith("missing:") for f in facts)


def in_question(route: dict[str, Any], doc_ids: Sequence[str]) -> list[str]:
    """The reports of the companies the question names; all when it names none in scope."""
    return [d for d in doc_ids if company(d) in route["companies"]] or list(doc_ids)


def target_facts(route: dict[str, Any], doc_ids: Sequence[str], db_path: Path) -> list[Fact]:
    """The targets each company's newest report in scope lists on the question's topics, those of
    the statuses it asks for, if any. A company with none is a fact too."""
    topics, statuses = route.get("target_topics") or [], route.get("target_statuses") or []
    if not topics:
        return []
    about = ", ".join(target_topics()[t].split(" (")[0].lower() for t in topics)
    asked = f" with status {' or '.join(statuses).replace('_', ' ')}" if statuses else ""
    facts: list[Fact] = []
    for key, (doc_id, listed) in company_targets(db_path, in_question(route, doc_ids)).items():
        found = [t for t in listed if t["topic"] in topics]
        found = [t for t in found if not statuses or t["status"] in statuses]
        facts += [target_fact(doc_id, t) for t in found[:TARGETS_A_COMPANY]]
        rest = len(found) - TARGETS_A_COMPANY
        if rest > 0 or not found:
            many = f"{rest} more targets" if found else "no target"
            note = f"{label(key)}: {many}{asked} listed on {about} · {report_name(doc_id)}."
            facts.append(Fact(f"missing:{key}:targets", note))
    return facts


def target_fact(doc_id: str, target: dict[str, Any]) -> Fact:
    """A target as its report's summary lists it: the goal, then what it gives of level, base year,
    deadline, status and progress."""
    told = [("level", target["target_value"]), ("base year", target["base_year"]),
            ("by", target["target_year"]), ("status", target["status"].replace("_", " ")),
            ("progress", target["progress"])]  # fmt: skip
    text = f"Target, {label(doc_id)}: {target['goal']}"
    text += "".join(f" · {name} {value}" for name, value in told if value)
    pages = tuple(target["pages"])
    where = f"{'p.' if len(pages) == 1 else 'pp.'} {', '.join(map(str, pages))}"
    unread = f"{', '.join(target['unverified'])} not found on the cited page"
    known = ((label(doc_id), coverage_year(doc_id) or 0, unread),) if target["unverified"] else ()
    text += f" · caution: {unread}" if known else ""
    return Fact(f"target:{doc_id}:{target['id']}", f"{text} · {report_name(doc_id)}, {where}",
                doc_id, (), pages, warnings=known)  # fmt: skip


def kpi_facts(route: dict[str, Any], doc_ids: Sequence[str], db_path: Path) -> list[Fact]:
    """Facts for a KPI question: values per company and year, their changes, and across
    companies their ranking and sum in a common unit. Each company has one series (D95): a
    year's value comes from its newest report in scope that gives it, so two reports of one
    company never count it twice. A requested year or company with no value is a fact too, so
    the model can say what is missing."""
    if route["intent"] == "text" or not route["metrics"]:
        return []
    docs = in_question(route, doc_ids)
    schema = load_schema()
    facts: list[Fact] = []
    for metric in route["metrics"]:
        name = schema.metrics[metric].name
        focus: dict[str, tuple[int, dict]] = {}  # company -> (year, row) compared across them
        changes: dict[str, tuple[int, int, float]] = {}
        found = company_series(db_path, docs, metric)
        for key in dict.fromkeys(company(d) for d in docs):
            series = found.get(key, {})
            asked = sorted(set(route["years"]))  # a change runs from the earlier year
            if not series:
                note = f"{name}, {label(key)}: no value in its reports' KPI tables."
                facts.append(Fact(f"missing:{key}:{metric}", note))
                continue
            have = sorted(series)
            span = f"{have[0]} to {have[-1]}"
            for y in asked:
                if y not in series:
                    facts.append(Fact(f"missing:{key}:{metric}:{y}",
                                      f"{name}, {label(key)} {y}: not given; its"
                                      f" reports' tables cover {span}."))  # fmt: skip
            years = [y for y in asked if y in series]
            if route["intent"] == "trend" and len(asked) == 2:  # "from 2023 to 2025": 2024 too
                years = [y for y in have if asked[0] <= y <= asked[1]]
            if not years:
                if asked:
                    continue
                latest = max(coverage_year(d) or 0 for d in docs if company(d) == key)
                years = [latest if latest in series else have[-1]]
            if (
                route["intent"] in ("trend", "compare")
                and len(years) == 1
                and years[0] - 1 in series
            ):
                years = [years[0] - 1, years[0]]
            facts += [value_fact(series[y]["doc_id"], metric, y, series[y]) for y in years]
            focus[key] = (years[-1], series[years[-1]])
            if len(years) >= 2 and route["intent"] in ("trend", "compare"):
                pct = change(series, years[0], years[-1])
                if pct is not None:
                    changes[key] = (years[0], years[-1], pct)
                    a, b = series[years[0]], series[years[-1]]
                    values = f"{written(a)} to {with_unit(written(b), b['unit_std'])}"
                    own = (b["unit"] or "").replace(" ", "")
                    if a["unit"] == b["unit"] and own and own != b["unit_std"]:
                        values = f"{written(a)} to {written(b)} {b['unit']}"
                    text = (f"Change in {name}, {label(key)} {years[0]} to"
                            f" {years[-1]}: {change_text(pct, b['unit_std'])}"
                            f" ({values}) · computed by code")  # fmt: skip
                    known = flagged(key, years[0], a) + flagged(key, years[-1], b)
                    ends = value_id(metric, years[0], a), value_id(metric, years[-1], b)
                    facts.append(Fact(f"change:{key}:{metric}:{years[0]}:{years[-1]}", text,
                                      warnings=known, made_of=ends))  # fmt: skip
        moved = [f for f in facts if f.fact_id.startswith("change:") and f":{metric}:" in f.fact_id]
        facts += across_reports(name, metric, focus, changes, moved)
    return facts


def across_reports(
    name: str,
    metric: str,
    focus: dict[str, tuple[int, dict]],
    changes: dict[str, tuple[int, int, float]],
    moved: Sequence[Fact] = (),
) -> list[Fact]:
    """Ranking and sum of the companies' values in one unit, and the ranking of their changes
    (`moved`: the facts that state them)."""
    out: list[Fact] = []
    units = {row["unit_std"] for _, row in focus.values()}
    if (
        len(focus) > 1
        and len(units) == 1
        and all(r["value_std"] is not None for _, r in focus.values())
    ):
        unit = units.pop()
        known = tuple(w for key, (y, r) in focus.items() for w in flagged(key, y, r))
        values = tuple(value_id(metric, y, r) for y, r in focus.values())
        ranked = sorted(focus.items(), key=lambda kv: -kv[1][1]["value_std"])
        order = " > ".join(f"{label(d)} {number(r['value_std'])} {unit} ({y})"
                           for d, (y, r) in ranked)  # fmt: skip
        out.append(Fact(f"ranking:{metric}", f"Ranking by {name}, each company's latest year"
                        f" asked, in {unit}: {order} · computed by code",
                        warnings=known, made_of=values))  # fmt: skip
        if unit != "%" and not unit.startswith("per "):  # shares and rates do not add up
            total = sum(r["value_std"] for _, r in focus.values())
            who = ", ".join(label(d) for d in focus)
            millions = f" ({total / 1_000_000:,.2f} million)" if abs(total) >= 1_000_000 else ""
            out.append(Fact(f"sum:{metric}", f"Sum of {name} over {who}: {number(total)} {unit}"
                            f"{millions} · computed by code", warnings=known,
                            made_of=values))  # fmt: skip
    if len(changes) > 1:
        ranked = sorted(changes.items(), key=lambda kv: -kv[1][2])
        schema = load_schema()
        unit = schema.dimensions[schema.metrics[metric].dimension].unit
        order = " > ".join(f"{label(d)} {change_text(by, unit)}"
                           f" ({a} to {b})"
                           for d, (a, b, by) in ranked)  # fmt: skip
        out.append(Fact(f"change_ranking:{metric}",
                        f"Ranking by change in {name}: {order} · computed by code",
                        warnings=tuple(w for f in moved for w in f.warnings),
                        made_of=tuple(i for f in moved for i in f.made_of)))  # fmt: skip
    return out


# --- verify -----------------------------------------------------------------------------------


# the checks themselves are in esg.qa.verify; `unsupported` is shared with the chain


def ranked_by_code(facts: Iterable[Fact]) -> bool:
    """Whether the facts already rank the companies, in one unit."""
    return any(f.fact_id.startswith("ranking:") for f in facts)


# --- the graph --------------------------------------------------------------------------------


def build_graph(
    chunks: Sequence[Chunk],
    retriever: Any,
    db_path: Path = paths.DB,
    settings: dict[str, Any] | None = None,
    ask: Ask | None = None,
) -> Any:
    settings = settings or config()
    ask_model = ask or llm.ask
    alone = llm.model_config("qa_answer") | {"model": settings["model"]}  # passages alone

    def route(state: State) -> State:
        prompt = llm.fill(settings["router_prompt"], reports=report_lines(state["doc_ids"]),
                      metrics=metric_lines(), topics=topic_lines(),
                      question=state["question"])  # fmt: skip
        try:
            out = ask_model(prompt, route_model(state["doc_ids"]), settings)
        except Exception as e:  # the passages still answer: a failed route must not stop them
            print(f"route: {type(e).__name__}: {e}; answering from passages", file=sys.stderr)
            out = None
        decided = out.model_dump() if out is not None else {}
        return {"route": {"intent": decided.get("intent", "text"),
                          "metrics": decided.get("metrics", []),
                          "companies": decided.get("companies", []),
                          "years": decided.get("years", []),
                          "target_topics": decided.get("target_topics", []),
                          "target_statuses": decided.get("target_statuses", [])}}  # fmt: skip

    def retrieve(state: State) -> State:
        context = chain.build_context(state["question"], chunks, retriever, "retrieved",
                                settings["budget_words"])  # fmt: skip
        return {"context": context}

    def facts(state: State) -> State:
        found = gather_facts(state["route"], state["doc_ids"], db_path)
        return {"facts": found, "attempts": 0, "problems": []}

    def passages_answer(state: State) -> Answer:
        question, docs = state["question"], state["doc_ids"]
        return chain.answer_from_context(question, docs, state["context"], alone, ask=ask_model)

    def answer(state: State) -> State:
        docs, attempts = state["doc_ids"], state["attempts"] + 1
        if from_passages(docs, state["facts"]):
            return {"result": passages_answer(state), "attempts": attempts}
        names = {d: report_name(d) for d in state["doc_ids"]}
        context_text, labels = passages(state["context"], names)
        facts_text = "\n".join(f.text for f in state["facts"]) or "(none)"
        labels |= {f"F{n}": f.fact_id for n, f in enumerate(state["facts"], start=1)}
        feedback = ""
        if state["problems"]:
            last = state["draft"].answer if state.get("draft") is not None else "(none)"
            feedback = ("\n## Your last answer\n\n" + last + "\n\nFix this: "
                        + " ".join(state["problems"]) + "\n")  # fmt: skip
        prompt = llm.fill(settings["prompt"], reports=report_lines(state["doc_ids"]),
                      facts=facts_text, context=context_text or "(none)",
                      question=state["question"], feedback=feedback)  # fmt: skip
        draft = ask_model(prompt, AnswerOutput, settings)
        if len(docs) == 1 and draft is not None and not draft.found:
            # the values read did not answer it; the passages may (a metric near a KPI)
            other = passages_answer(state)
            if other.found:
                return {"result": other, "attempts": attempts}
        read = [facts_text, context_text, *state.get("one_unit", [])]
        return {"draft": draft, "labels": labels, "attempts": attempts,
                "context_text": "\n\n".join(read)}  # fmt: skip

    def verify(state: State) -> State:
        if state.get("result") is not None:
            return {"problems": []}  # checked as it was written
        draft = state["draft"]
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
        if draft.found:  # the model also read the reports' periods
            source = report_lines(state["doc_ids"]) + "\n" + state["context_text"]
            missing = unsupported(draft.answer, source, state["question"])
        if missing:
            problems.append("These numbers are in neither the facts nor the passages: "
                            f"{', '.join(missing)}. Write numbers exactly as the facts write"
                            " them and do not calculate.")  # fmt: skip
        first = state["attempts"] == 1 and draft.found and not ranked_by_code(state["facts"])
        one_unit = in_one_unit(draft.answer) if first else []
        if one_unit:
            problems.append("The values you compare are written in different units. In one unit:"
                            f" {'; '.join(one_unit)}. Compare them by these, and write each value"
                            " as its report does.")  # fmt: skip
        return {"problems": problems, "one_unit": one_unit or state.get("one_unit", [])}

    def next_step(state: State) -> str:
        again = state["attempts"] <= settings["answer_again"]
        return "answer" if state["problems"] and again else END

    graph = StateGraph(State)
    graph.add_node("route", route)
    graph.add_node("retrieve", retrieve)
    graph.add_node("facts", facts)
    graph.add_node("answer", answer)
    graph.add_node("verify", verify)
    graph.add_edge(START, "route")
    graph.add_edge(START, "retrieve")  # the search does not wait for the route
    graph.add_edge("route", "facts")
    graph.add_edge(["facts", "retrieve"], "answer")  # once both are done
    graph.add_edge("answer", "verify")
    graph.add_conditional_edges("verify", next_step, {"answer": "answer", END: END})
    return graph.compile()


def answer_question(
    question: str,
    doc_ids: str | Sequence[str],
    chunks: Sequence[Chunk],
    retriever: Any,
    db_path: Path = paths.DB,
    settings: dict[str, Any] | None = None,
    ask: Ask | None = None,
    mode: str | None = None,  # noqa: ARG001 - the chain's signature, so evals can swap them
) -> GraphAnswer | Answer:
    """Run the query graph on one question over the reports in `doc_ids`."""
    docs = [doc_ids] if isinstance(doc_ids, str) else list(doc_ids)
    start = time.perf_counter()
    graph = build_graph(chunks, retriever, db_path, settings, ask)
    state = graph.invoke({"question": question, "doc_ids": docs})
    return package(question, docs, state, round(time.perf_counter() - start, 1))


def with_values(cited: Sequence[str], sources: dict[str, Any]) -> tuple[str, ...]:
    """The ids an answer cites, each computed fact followed by the values it was computed from: a
    reader checks a change on the pages of its two values, whichever the model cited."""
    out: dict[str, None] = {}
    for i in cited:
        out |= dict.fromkeys((i, *(v for v in getattr(sources[i], "made_of", ()) if v in sources)))
    return tuple(out)


def package(
    question: str, docs: Sequence[str], state: State, seconds: float
) -> GraphAnswer | Answer:
    """The answer from the graph's final state: its sources, citations and the numbers checked."""
    if state.get("result") is not None:
        return replace(state["result"], seconds=seconds)
    sources: dict[str, Any] = {c.chunk_id: c for c in state["context"]}
    sources |= {f.fact_id: f for f in state["facts"]}
    draft = state.get("draft")
    ids = tuple(sources)
    if draft is None:
        return GraphAnswer(question, "", False, None, None, (), ids, state.get("context_text", ""),
                           seconds, valid=False, route=state["route"],
                           attempts=state.get("attempts", 0), sources=sources)  # fmt: skip
    labels = state["labels"]
    cited = [labels.get(c.strip().strip("[]")) for c in draft.citations]
    source = report_lines(docs) + "\n" + state["context_text"]
    missing = unsupported(draft.answer, source, question) if draft.found else []
    return GraphAnswer(
        question=question,
        answer=chain.without_labels(draft.answer, labels),
        found=draft.found,
        value=draft.value,
        unit=draft.unit,
        citations=with_values([c for c in cited if c], sources),
        context=ids,
        context_text=state["context_text"],
        seconds=seconds,
        route=state["route"],
        verified=not state["problems"],
        unverified=tuple(missing),
        attempts=state["attempts"],
        sources=sources,
    )


def main(argv: list[str] | None = None) -> int:
    from esg.indexing.index import load_chunks, load_retriever
    from esg.parsing.parse import active_docs

    parser = argparse.ArgumentParser(description="Ask the query graph one question.")
    parser.add_argument("question")
    parser.add_argument("--docs", nargs="+", help="default: params.yaml active_docs")
    args = parser.parse_args(argv)
    docs = args.docs or active_docs()
    chunks = load_chunks(docs)
    out = answer_question(args.question, docs, chunks, load_retriever(docs))
    print(out.answer)
    print(f"\nroute: {out.route}")
    for c in out.citations:
        source = out.sources[c]
        where = (f"{source.doc_id} p. {', '.join(map(str, source.pages))}"
                 if isinstance(source, Chunk) else source.text)  # fmt: skip
        print(f"- {c}: {where}")
    if not out.verified:
        print(f"⚠ not verified: {', '.join(out.unverified) or 'see the citations'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
