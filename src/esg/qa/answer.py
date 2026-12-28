"""Answer a question about one report, or several, from their indexed chunks (the Phase 4
baseline).

The answer comes from passages of the report, never from the model's memory:

1. Context, one of three ways (`mode`):
   - retrieved: the chosen retriever's chunks, best first, within a word budget
   - expand_tables: the same, but a retrieved table row brings its whole table ("find small,
     read big"), for questions that need the rows around the one that matched
   - full: every chunk of the report in reading order, the long-context baseline
2. The prompt (configs/models.yaml `qa_answer`) gives the passages as "[C1] (p. 29) ...".
3. The model returns a JSON object (answer, found, value, unit, citations). The citations are
   mapped back to chunk ids, so every answer points at pages, elements and cell boxes.
4. Code checks every number of the answer against the passages, the reports' header and the
   question (esg.qa.verify), as the query graph does; numbers not found mark it unverified.

Over several reports, each passage also names its report ("[C3] (Amazon, 2025 Sustainability
Report, p. 46)"), the prompt lists every report with its period, and the prompt is
`qa_answer.corpus_prompt`.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from esg import llm, tracing
from esg.indexing.chunks import Chunk, within_budget
from esg.qa.verify import unsupported

CONTEXTS = ("retrieved", "expand_tables", "full")
POOL = 50  # chunks ranked before the budget is filled


class AnswerOutput(BaseModel):
    answer: str
    found: bool
    value: float | None = None
    unit: str | None = None
    citations: list[str] = []


@dataclass(frozen=True)
class Answer:
    question: str
    answer: str
    found: bool
    value: float | None
    unit: str | None
    citations: tuple[str, ...]  # chunk ids
    context: tuple[str, ...]  # the chunk ids the model read, in order
    context_text: str  # the passages as the model read them
    seconds: float
    valid: bool = True  # False when the model's output did not parse
    # set by code once every number of the answer is found in its sources (esg.qa.verify); an
    # answer built any other way claims nothing
    verified: bool = False
    unverified: tuple[str, ...] = ()  # the numbers not found


def expand_tables(ranked: Sequence[Chunk], chunks: Sequence[Chunk]) -> list[Chunk]:
    """The ranked chunks, each table row replaced by all rows of its table in table order."""
    rows: dict[str, list[Chunk]] = {}
    for c in chunks:
        if c.row is not None:
            rows.setdefault(c.element_ids[0], []).append(c)
    out, seen = [], set()
    for c in ranked:
        for x in rows[c.element_ids[0]] if c.row is not None else [c]:
            if x.chunk_id not in seen:
                seen.add(x.chunk_id)
                out.append(x)
    return out


def build_context(
    question: str, chunks: Sequence[Chunk], retriever: Any, mode: str, budget: int
) -> list[Chunk]:
    """The chunks the model reads for `question`."""
    if mode not in CONTEXTS:
        raise ValueError(f"unknown context mode {mode!r}; choose from {CONTEXTS}")
    if mode == "full":
        return list(chunks)
    by_id = {c.chunk_id: c for c in chunks}
    with tracing.span("retrieve", "RETRIEVER", question=question, mode=mode) as span:
        ranked = [by_id[i] for i in retriever.search(question, POOL) if i in by_id]
        if mode == "expand_tables":
            ranked = expand_tables(ranked, chunks)
        context = within_budget(ranked, budget)
        tracing.outputs(span, tracing.documents(context))
    return context


def passages(
    context: Sequence[Chunk], names: dict[str, str] | None = None
) -> tuple[str, dict[str, str]]:
    """The context as labelled passages, and each label's chunk id. With `names` (doc_id ->
    report name), each passage also names its report."""
    labels, parts = {}, []
    for n, c in enumerate(context, start=1):
        label = f"C{n}"
        labels[label] = c.chunk_id
        pages = ", ".join(str(p) for p in c.pages)
        where = f"{'p.' if len(c.pages) == 1 else 'pp.'} {pages}"
        if names:
            where = f"{names.get(c.doc_id, c.doc_id)}, {where}"
        parts.append(f"[{label}] ({where}) {c.text}")
    return "\n\n".join(parts), labels


def report_name(doc_id: str) -> str:
    """A report's company and title, such as "Amazon, 2025 Sustainability Report"."""
    from esg.ingestion.manifest import display_name, load_reports

    report = next((r for r in load_reports() if r.doc_id == doc_id), None)
    if report is None:
        return doc_id
    return f"{display_name(report.company)}, {report.report_title}"


def report_period(doc_id: str) -> str:
    """The fiscal year a report covers and its dates, such as "FY2025, 2024-01-29 to 2025-01-26"."""
    from esg.ingestion.manifest import load_reports

    report = next((r for r in load_reports() if r.doc_id == doc_id), None)
    if report is None:
        return "period unknown"
    return f"FY{report.coverage_fiscal_year}, {report.period_start} to {report.period_end}"


def report_line(doc_id: str) -> str:
    """The report's title, company and period from the manifest, for the prompt."""
    from esg.ingestion.manifest import load_reports

    report = next((r for r in load_reports() if r.doc_id == doc_id), None)
    if report is None:
        return doc_id
    return (
        f"{report.report_title} ({report.company}), fiscal year FY{report.coverage_fiscal_year}:"
        f" {report.period_start} to {report.period_end}"
    )


def reports_header(docs: Sequence[str]) -> str:
    """The report or reports as the prompt names them, with their periods."""
    if len(docs) == 1:
        return report_line(docs[0])
    return "\n".join(f"- {report_name(d)}: {report_period(d)}" for d in docs)


def build_prompt(
    prompt_file: str, doc_id: str | Sequence[str], context_text: str, question: str
) -> str:
    docs = [doc_id] if isinstance(doc_id, str) else list(doc_id)
    header = reports_header(docs)
    return llm.fill(prompt_file, report=header, context=context_text, question=question)


BRACKETS = re.compile(r"\s*([(\[])([^()\[\]]*)([)\]])")
BETWEEN_LABELS = re.compile(r"\band\b|[\s&]+")


def without_labels(text: str, labels: Collection[str]) -> str:
    """An answer without the ids of its passages and facts, which the model at times writes into
    the text too: "audits them (C2)." and "(FY2025, C1)". They mean nothing to a reader, who gets
    the sources beside the answer. Only ids this answer was given, in brackets, are left out."""

    def only_labels(part: str) -> bool:
        words = BETWEEN_LABELS.sub(" ", part).split()
        return bool(words) and all(w in labels for w in words)

    def cleaned(match: re.Match[str]) -> str:
        parts = re.split(r"[,;]", match[2])
        kept = [p for p in parts if not only_labels(p)]
        if len(kept) == len(parts):
            return match[0]
        inside = ",".join(kept).strip()
        return f" {match[1]}{inside}{match[3]}" if inside else ""

    return BRACKETS.sub(cleaned, text)


SENTENCE_END = ".!?。\"')]”’»"


def cut_off(text: str) -> bool:
    """Whether an answer stops mid-sentence. Of 1,932 answers logged to MLflow, all but one
    ended with a full stop or a closing quote; that one ("... Sustainability Report that it")
    had been cut off."""
    text = text.rstrip()
    return bool(text) and text[-1] not in SENTENCE_END


def answer_question(
    question: str,
    doc_id: str | Sequence[str],
    chunks: Sequence[Chunk],
    retriever: Any,
    mode: str | None = None,
    config: dict[str, Any] | None = None,
) -> Answer:
    """Answer `question` from the chunks of one report, or of several (`doc_id` a list), with the
    configured model."""
    config = config or llm.model_config("qa_answer")
    mode = mode or config["context"]
    docs = [doc_id] if isinstance(doc_id, str) else list(doc_id)
    context = build_context(question, chunks, retriever, mode, config["budget_words"])
    return answer_from_context(question, docs, context, config, mode)


def answer_from_context(
    question: str,
    docs: Sequence[str],
    context: Sequence[Chunk],
    config: dict[str, Any] | None = None,
    mode: str | None = None,
    ask: Callable[..., Any] | None = None,
) -> Answer:
    """The model's answer to `question` from the passages it is given."""
    ask = ask or llm.ask
    config = config or llm.model_config("qa_answer")
    mode = mode or config["context"]
    names = {d: report_name(d) for d in docs} if len(docs) > 1 else None
    context_text, labels = passages(context, names)
    prompt_file = config["corpus_prompt"] if len(docs) > 1 else config["prompt"]
    prompt = build_prompt(prompt_file, docs, context_text, question)
    run_config = config | {"num_ctx": config["full_num_ctx" if mode == "full" else "num_ctx"]}
    start = time.perf_counter()
    with tracing.span("answer", question=question, passages=len(context)) as span:
        out = ask(prompt, AnswerOutput, run_config)
        if out is not None and cut_off(out.answer):  # stopped mid-sentence: asked once more
            out = ask(prompt, AnswerOutput, run_config) or out
        tracing.outputs(span, out.model_dump() if out is not None else None)
    seconds = round(time.perf_counter() - start, 1)
    ids = tuple(c.chunk_id for c in context)
    if out is None:
        return Answer(question, "", False, None, None, (), ids, context_text, seconds, valid=False)
    cited = [labels.get(c.strip().strip("[]")) for c in out.citations]
    # every number against what the model read: the reports' header, the passages, the question
    source = reports_header(docs) + "\n" + context_text
    missing = unsupported(out.answer, source, question) if out.found else []
    return Answer(
        question=question,
        answer=without_labels(out.answer, labels),
        found=out.found,
        value=out.value,
        unit=out.unit,
        citations=tuple(dict.fromkeys(c for c in cited if c)),
        context=ids,
        context_text=context_text,
        seconds=seconds,
        verified=not missing,
        unverified=tuple(missing),
    )
