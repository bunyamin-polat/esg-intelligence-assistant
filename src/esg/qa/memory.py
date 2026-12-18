"""Conversations the server keeps: LangGraph's checkpointer stores each conversation's state
under its id (the graph's `thread_id`), in SQLite at data/app/conversations.sqlite.

A follow-up ("and in 2024?") is understood from the turns the server holds. The browser still
sends its own turns: they are used when the server holds none for the conversation, after a
restart or on another instance of the app, so a conversation never loses its thread.

The state holds the answer's passages, facts and drafts as well, so their types are named here:
the checkpointer only reads back types it is told about (`allowed_msgpack_modules`).
"""

from __future__ import annotations

import sqlite3
from functools import cache
from pathlib import Path
from typing import Any

from esg import paths

PATH = paths.DATA / "app" / "conversations.sqlite"
TYPES = [  # what a conversation's state holds besides plain values
    ("esg.indexing.chunks", "Chunk"),
    ("esg.qa.answer", "Answer"),
    ("esg.qa.answer", "AnswerOutput"),
    ("esg.qa.graph", "Fact"),
    ("esg.qa.graph", "GraphAnswer"),
    ("esg.qa.understand", "Turn"),
]


def saver(path: Path | None = None) -> Any:
    """The checkpointer, one per process and file."""
    return _saver(path or PATH)


@cache
def _saver(path: Path) -> Any:
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
    from langgraph.checkpoint.sqlite import SqliteSaver

    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, check_same_thread=False)  # the app answers in threads
    return SqliteSaver(connection, serde=JsonPlusSerializer(allowed_msgpack_modules=TYPES))


def config(conversation_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": conversation_id}}


def turns(conversation_id: str, path: Path | None = None) -> list[Any]:
    """The conversation's turns (esg.qa.understand.Turn) the server holds, oldest first."""
    path = path or PATH
    if not path.exists():
        return []
    found = saver(path).get_tuple(config(conversation_id))
    if found is None:
        return []
    return list(found.checkpoint["channel_values"].get("turns", []))
