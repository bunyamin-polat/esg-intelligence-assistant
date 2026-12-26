"""Routes that answer questions, keep what readers say about the answers, and ask the jury."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from esg.api import library
from esg.api.library import cfg, known

router = APIRouter()
MAX_REPORTS = 200  # in one question: the whole library, however many reports are uploaded
NO_JURY_KEY = "Asking the jury needs OPENROUTER_API_KEY: add it to .env"


class AskedBefore(BaseModel):
    question: str = Field(max_length=1000)
    answer: str = Field(max_length=4000)


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=1000)
    doc_ids: list[str] = Field(min_length=1, max_length=MAX_REPORTS)
    # the conversation's earlier turns, oldest first, so a follow-up can be understood
    history: list[AskedBefore] = Field(default=[], max_length=10)
    # the conversation's id (a UUID the browser makes): the server keeps its turns; `history`
    # stands in when the server holds none (a restart, another instance)
    conversation_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9-]{8,64}$")


class Source(BaseModel):
    doc_id: str = Field(pattern=r"^[a-z0-9_]{3,80}$")
    page: int = Field(ge=1, le=5000)


class FeedbackRequest(BaseModel):
    verdict: Literal["right", "wrong"]
    question: str = Field(min_length=1, max_length=1000)
    understood_as: str | None = Field(default=None, max_length=1000)
    answer: str = Field(max_length=4000)
    found: bool | None = None
    doc_ids: list[str] = Field(min_length=1, max_length=MAX_REPORTS)
    sources: list[Source] = Field(default=[], max_length=40)
    conversation_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9-]{8,64}$")
    note: str = Field(default="", max_length=1000)


def prepared(request: Request, body: AskRequest) -> tuple[Any, Any, list[Any]]:
    """The question's chunks, search and history; 409 for a report not indexed yet."""
    for doc_id in body.doc_ids:
        if not known(request, doc_id)["indexed"]:
            raise HTTPException(409, f"{doc_id} is not indexed yet: run the pipeline")
    from esg.qa.understand import Turn

    chunks, retriever = library.index_of(tuple(body.doc_ids), cfg(request).chunk_dir)
    return chunks, retriever, [Turn(t.question, t.answer) for t in body.history]


def answered(
    request: Request, body: AskRequest, understood: Any, out: Any, chunks: Any
) -> dict[str, Any]:
    asked = understood.question
    return answer_json(out, {c.chunk_id: c for c in chunks}) | {
        "understood_as": asked if asked.strip() != body.question.strip() else None,
        "off_topic": understood.kind == "off_topic",
        "answer_id": for_jury(request, body, understood, out),
    }


def for_jury(request: Request, body: AskRequest, understood: Any, out: Any) -> str | None:
    """Keep the answer with the text it was given, so the jury can be asked about it; None
    for an answer with nothing to judge, or when it cannot be kept (the answer still goes)."""
    from esg.qa import jury

    context = getattr(out, "context_text", None)
    if understood.kind == "off_topic" or not out.valid or not isinstance(context, str):
        return None
    system = "graph" if hasattr(out, "route") else "chain"
    try:
        return jury.keep(understood.question, out.answer, out.found, body.doc_ids, system,
                         context, cfg(request).jury)  # fmt: skip
    except (OSError, sqlite3.Error):
        return None


@router.post("/api/ask")
def ask(request: Request, body: AskRequest) -> dict[str, Any]:
    from esg.qa import ask as qa

    chunks, retriever, history = prepared(request, body)
    understood, out = qa.answer_in_conversation(
        body.question, body.doc_ids, history, chunks, retriever,
        conversation_id=body.conversation_id,
    )  # fmt: skip
    return answered(request, body, understood, out, chunks)


@router.post("/api/ask/stream")
def ask_stream(request: Request, body: AskRequest) -> StreamingResponse:
    """The same answer as /api/ask, with each step sent as it ends (server-sent events):
    {"type": "step", "step": "understand"} ..., then {"type": "answer", ...} or
    {"type": "error", "message": ...}."""
    from esg.qa import ask as qa

    chunks, retriever, history = prepared(request, body)

    def events() -> Iterator[str]:
        stream = qa.stream_in_conversation(
            body.question, body.doc_ids, history, chunks, retriever, body.conversation_id
        )
        for kind, value in stream:
            if kind == "step":
                event = {"type": "step", "step": value}
            elif kind == "done":
                event = {"type": "answer"} | answered(request, body, *value, chunks)
            else:
                event = {"type": "error", "message": f"{type(value).__name__}: {value}"}
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)


@router.get("/api/conversations/{conversation_id}")
def conversation(conversation_id: str) -> dict[str, Any]:
    """The turns the server keeps for a conversation, oldest first."""
    from esg.qa import memory

    turns = memory.turns(conversation_id)
    return {"conversation_id": conversation_id,
            "turns": [{"question": t.question, "answer": t.answer} for t in turns]}  # fmt: skip


@router.post("/api/feedback", status_code=201)
def feedback(request: Request, body: FeedbackRequest) -> dict[str, int]:
    """Keep a reader's mark on an answer (esg.qa.feedback)."""
    from esg.qa import feedback as marks

    mark = marks.Mark(
        verdict=body.verdict, question=body.question, answer=body.answer,
        doc_ids=body.doc_ids, sources=[s.model_dump() for s in body.sources],
        understood_as=body.understood_as, found=body.found,
        conversation_id=body.conversation_id, note=body.note.strip(),
    )  # fmt: skip
    path = cfg(request).feedback
    return {"id": marks.record(mark) if path is None else marks.record(mark, path)}


@router.post("/api/answers/{answer_id}/jury")
def ask_jury(request: Request, answer_id: str) -> dict[str, Any]:
    """Ask the jury about an answer the app gave (esg.qa.jury); the verdict it gave before,
    when it was asked already, at no cost."""
    from esg.qa import jury

    path = cfg(request).jury
    found = jury.kept(answer_id, path)
    if found is None:
        raise HTTPException(404, "This answer is no longer kept: ask the question again")
    kept_verdict = jury.verdict_of(found, path)
    if kept_verdict is not None:
        return kept_verdict
    if not cfg(request).has_key():
        raise HTTPException(409, NO_JURY_KEY)
    return jury.judge(found, path=path)


@router.get("/api/judged")
def judged(request: Request) -> dict[str, Any]:
    """The answers and summary bullets a jury of three model families judged, and the app's
    answers it was asked about (none when the store cannot be read)."""
    from esg.eval import judged as recorded
    from esg.qa import jury

    try:
        app_answers = jury.asked(cfg(request).jury)
    except (OSError, sqlite3.Error):
        app_answers = []
    return recorded.load(cfg(request).judged) | {"app": app_answers}


def answer_json(out: Any, chunks: dict[str, Any]) -> dict[str, Any]:
    """An answer of the chain or the graph, with each cited source's report, pages and boxes.
    The graph brings its own sources (chunks and facts); the chain cites chunk ids."""
    from esg.qa.graph import Fact, cautions

    sources = getattr(out, "sources", None) or chunks
    facts = [s for i in out.citations if isinstance(s := sources.get(i), Fact)]
    cited = []
    for n, source_id in enumerate(out.citations, start=1):
        s = sources.get(source_id)
        if s is None:
            continue
        is_fact = isinstance(s, Fact)
        cited.append({
            "n": n, "id": source_id, "kind": "fact" if is_fact else "passage",
            "doc_id": s.doc_id, "pages": list(s.pages),
            "text": s.text.split("] ", 1)[-1] if is_fact else s.text[:600],
            "boxes": [{"page": p, "bbox": list(b)} for p, b in s.boxes],
        })  # fmt: skip
    return {
        "answer": out.answer, "found": out.found, "value": out.value, "unit": out.unit,
        "system": "graph" if hasattr(out, "route") else "chain",
        "route": getattr(out, "route", None), "verified": getattr(out, "verified", False),
        "unverified": list(getattr(out, "unverified", ())), "seconds": out.seconds,
        "valid": out.valid, "citations": cited,
        "cautions": cautions(facts),  # the check flags of the values the answer cites
    }  # fmt: skip
