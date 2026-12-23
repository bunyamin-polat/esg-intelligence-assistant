"""What readers say about the answers (T175): each answer can be marked right or wrong, with a
note. A mark is kept in SQLite (data/app/feedback.sqlite) with the question as asked and as
understood, the answer, its sources, the reports in scope, the conversation and the app's
version, so it can be traced back and a wrong answer can become a question of an evaluation set.

    uv run python -m esg.qa.feedback            # the answers marked wrong, as candidate questions

The candidates are not reference answers: a jury of three model families checks a question and
its answer on the report before any set takes it, as for every reference set.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any, Literal

import yaml

from esg import paths

PATH = paths.DATA / "app" / "feedback.sqlite"
SCHEMA = """
create table if not exists feedback (
    id integer primary key,
    at text not null,
    verdict text not null check (verdict in ('right', 'wrong')),
    question text not null,
    understood_as text,
    answer text not null,
    found integer,
    sources text not null,
    doc_ids text not null,
    conversation_id text,
    note text not null,
    version text not null
)"""


@dataclass(frozen=True)
class Mark:
    verdict: Literal["right", "wrong"]
    question: str
    answer: str
    doc_ids: Sequence[str]
    sources: Sequence[dict[str, Any]] = field(default_factory=tuple)  # {"doc_id", "page"}
    understood_as: str | None = None
    found: bool | None = None
    conversation_id: str | None = None
    note: str = ""


def record(mark: Mark, path: Path = PATH) -> int:
    """Keep a mark; its id."""
    path.parent.mkdir(parents=True, exist_ok=True)
    row = (
        datetime.now(UTC).isoformat(timespec="seconds"), mark.verdict, mark.question,
        mark.understood_as, mark.answer, None if mark.found is None else int(mark.found),
        json.dumps(list(mark.sources)), json.dumps(list(mark.doc_ids)), mark.conversation_id,
        mark.note, version("esg-intelligence-assistant"),
    )  # fmt: skip
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(SCHEMA)
        cursor = db.execute(
            "insert into feedback (at, verdict, question, understood_as, answer, found, sources,"
            " doc_ids, conversation_id, note, version) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            row,
        )
        return int(cursor.lastrowid or 0)


def marks(path: Path = PATH, verdict: str | None = None) -> list[dict[str, Any]]:
    """The marks kept, oldest first; only `verdict` ones if given."""
    if not path.exists():
        return []
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        query = (
            "select * from feedback" + (" where verdict = ?" if verdict else "") + " order by id"
        )
        rows = [dict(r) for r in db.execute(query, (verdict,) if verdict else ())]
    for row in rows:
        row["sources"], row["doc_ids"] = json.loads(row["sources"]), json.loads(row["doc_ids"])
    return rows


def candidates(path: Path = PATH) -> list[dict[str, Any]]:
    """The answers marked wrong as candidate questions of an evaluation set: the question as the
    app understood it, its reports, the answer the reader found wrong and why."""
    return [
        {
            "id": f"fb{m['id']}",
            "question": m["understood_as"] or m["question"],
            "scope": m["doc_ids"],
            "wrong_answer": m["answer"],
            "note": m["note"],
            "sources": m["sources"],
            "status": "candidate",  # a jury checks it on the report before a set takes it
        }
        for m in marks(path, "wrong")
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The answers readers marked wrong (T175).")
    parser.add_argument("--path", type=Path, default=PATH)
    args = parser.parse_args(argv)
    found = candidates(args.path)
    if not found:
        print("no answer marked wrong yet", file=sys.stderr)
        return 0
    print(yaml.safe_dump({"candidates": found}, sort_keys=False, allow_unicode=True), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
