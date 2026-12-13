"""A follow-up question made to stand on its own ("and this year?" -> "What were NVIDIA's Scope 1
emissions in 2025?"), before it is answered.

Each question is answered on its own: retrieval looks for its words and the query graph routes
it by the company, KPI and year it names. A follow-up that names none of them finds nothing,
so a model first writes it out from the conversation (the last turns, `TURNS`). A question that
already stands on its own comes back as it is, and so does any question when the model gives no
answer: the step can only add what the conversation says, never block a question.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from esg.extraction import llm

TURNS = 3  # the conversation's last questions and answers given to the model
ANSWER_CHARS = 400  # of each answer: enough to say what it was about
QUESTION_CHARS = 1000

Ask = Callable[[str, type[BaseModel], dict[str, Any]], Any]


@dataclass(frozen=True)
class Turn:
    question: str
    answer: str


class Standalone(BaseModel):
    question: str


def reports_text(doc_ids: Sequence[str]) -> str:
    from esg.qa.answer import report_name, report_period

    return "\n".join(f"- {report_name(d)}: {report_period(d)}" for d in doc_ids)


def history_text(history: Sequence[Turn]) -> str:
    lines = []
    for turn in history[-TURNS:]:
        answer = " ".join(turn.answer.split())
        if len(answer) > ANSWER_CHARS:
            answer = answer[:ANSWER_CHARS].rsplit(" ", 1)[0] + " …"
        lines.append(f"Q: {turn.question.strip()}\nA: {answer}")
    return "\n\n".join(lines)


def standalone(
    question: str,
    history: Sequence[Turn],
    doc_ids: Sequence[str],
    config: dict[str, Any] | None = None,
    ask: Ask | None = None,
) -> str:
    """`question` as it reads on its own; unchanged without history, or when the model gives no
    usable answer."""
    if not history:
        return question
    config = config or llm.model_config("qa_followup")
    ask = ask or llm.ask
    text = (llm.PROMPTS / config["prompt"]).read_text(encoding="utf-8")
    fills = {
        "reports": reports_text(doc_ids),
        "history": history_text(history),
        "question": question.strip(),
    }
    for key, value in fills.items():
        text = text.replace("{{" + key + "}}", value)
    reply = ask(text, Standalone, config)
    written = " ".join(reply.question.split()) if reply is not None else ""
    if not written or len(written) > QUESTION_CHARS:
        return question
    return written
