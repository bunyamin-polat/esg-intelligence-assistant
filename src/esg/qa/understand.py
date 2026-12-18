"""Every question understood before it is answered: written in the reports' terms, standing on its
own, or recognised as outside the reports.

Retrieval looks for a question's words and the query graph routes it by the company, KPI and year
it names. A question in a user's own words ("how much does NVIDIA pollute?"), a short one
("water?"), a long one that wraps its question in other text, or a follow-up that names nothing
("and the year before?") finds less than the same question in the reports' terms. One short call
writes it so (E22, E23):

- `reports`: the question as the system answers it. One that already names what it asks about
  in the reports' terms comes back word for word; the step only adds what the conversation, the
  reports in scope or the KPI names give, never numbers or findings.
- `off_topic`: a question no company report could answer, such as a request for code. It is not
  looked up; the app says what it answers instead. A wrong refusal costs more than looking up a
  question the reports cannot answer, so a question that names a company in scope (or one of
  its aliases) is never off topic, whatever the model says (E23: the model refused "Which
  companies produce NVIDIA's semiconductor wafers?").

Without a usable answer from the model, or when the call fails, the question is answered as
asked: the step can make a question clearer, never block it.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel

from esg import tracing
from esg.extraction import llm

TURNS = 3  # the conversation's last questions and answers given to the model
ANSWER_CHARS = 400  # of each answer: enough to say what it was about
QUESTION_CHARS = 1000
OFF_TOPIC = (
    "This assistant answers questions about the sustainability reports in the library: their "
    "environmental figures, targets, policies, people and governance, and the organisations and "
    "standards they name. This question is outside them."
)

Ask = Callable[[str, type[BaseModel], dict[str, Any]], Any]


@dataclass(frozen=True)
class Turn:
    question: str
    answer: str


@dataclass(frozen=True)
class Understood:
    question: str  # as the system answers it
    kind: Literal["reports", "off_topic"] = "reports"


class Reading(BaseModel):
    kind: Literal["reports", "off_topic"]
    question: str


def reports_text(doc_ids: Sequence[str]) -> str:
    from esg.qa.answer import report_name, report_period

    return "\n".join(f"- {report_name(d)}: {report_period(d)}" for d in doc_ids)


def kpis_text() -> str:
    from esg.extraction.schema import load_schema

    metrics = load_schema().metrics.values()
    return "\n".join(f"- {m.name}" for m in metrics if getattr(m, "role", "kpi") == "kpi")


def names_a_company(question: str, doc_ids: Sequence[str]) -> bool:
    """Whether `question` names a company of the reports in scope, by its name or an alias."""
    from esg.ingestion.manifest import load_companies, load_reports

    keys = {r.company for r in load_reports() if r.doc_id in doc_ids}
    companies = load_companies()
    names = set()
    for key in keys:
        entry = companies.get(key, {})
        names |= {key, *(str(a) for a in entry.get("aliases", []))}
        names |= {part.strip(" ()") for part in str(entry.get("name", "")).split(" (")}
    words = set(re.findall(r"[a-z0-9]+", question.casefold()))
    return any(set(re.findall(r"[a-z0-9]+", n.casefold())) <= words for n in names if n)


def history_text(history: Sequence[Turn]) -> str:
    if not history:
        return "(none)"
    lines = []
    for turn in history[-TURNS:]:
        answer = " ".join(turn.answer.split())
        if len(answer) > ANSWER_CHARS:
            answer = answer[:ANSWER_CHARS].rsplit(" ", 1)[0] + " …"
        lines.append(f"Q: {turn.question.strip()}\nA: {answer}")
    return "\n\n".join(lines)


def understand(
    question: str,
    history: Sequence[Turn],
    doc_ids: Sequence[str],
    config: dict[str, Any] | None = None,
    ask: Ask | None = None,
) -> Understood:
    """`question` as the system answers it, or recognised as off topic; as asked when the model
    gives no usable answer."""
    with tracing.span("understand", question=question, turns=len(history)) as span:
        understood = read(question, history, doc_ids, config, ask)
        tracing.outputs(span, {"question": understood.question, "kind": understood.kind})
    return understood


def read(
    question: str,
    history: Sequence[Turn],
    doc_ids: Sequence[str],
    config: dict[str, Any] | None,
    ask: Ask | None,
) -> Understood:
    config = config or llm.model_config("qa_understand")
    ask = ask or llm.ask
    text = (llm.PROMPTS / config["prompt"]).read_text(encoding="utf-8")
    fills = {
        "reports": reports_text(doc_ids),
        "kpis": kpis_text(),
        "history": history_text(history),
        "question": question.strip(),
    }
    for key, value in fills.items():
        text = text.replace("{{" + key + "}}", value)
    try:
        reply = ask(text, Reading, config)
    except Exception as e:  # a failed call must not stop the question from being answered
        print(f"understand: {type(e).__name__}: {e}; answering as asked", file=sys.stderr)
        return Understood(question)
    if reply is None:
        return Understood(question)
    if reply.kind == "off_topic" and not names_a_company(question, doc_ids):
        return Understood(question, "off_topic")
    if reply.kind == "off_topic":  # it names a company in scope: looked up as asked
        return Understood(question)
    written = " ".join(reply.question.split())
    if not written or len(written) > QUESTION_CHARS:
        return Understood(question)
    return Understood(written)
