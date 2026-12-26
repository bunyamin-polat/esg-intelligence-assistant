"""Answers kept for a question asked again (T176): the same question, as understood, over the same
reports, with the same models, prompts, code, index and database gets the answer it got before,
without searching or calling the model again.

The key is the question as the question step wrote it (standalone, so a follow-up keys as the
question it stands for), the reports in scope, and a fingerprint of everything else an answer
depends on: configs/models.yaml (every role, the search's settings included), the prompts the
answering roles name, the code that answers, reads the values, checks the numbers and searches, the
KPI schema, the catalogue (titles, periods, company names), each report's index meta and the
database file. A report built again, a setting or a prompt changed, or the code changed, and the
key is new, so no answer is ever served from before such a change. The flow takes the fingerprint
before it answers and keeps the answer only if it still holds after, so an answer written while a
build ended is not kept as one from after it.

Answers are kept in SQLite (data/app/answers.sqlite, not versioned); an answer the model's
output did not parse is not kept, nor one to an off-topic question. Delete the file to empty it.
`answer_cache.use` in configs/models.yaml switches it off.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import sqlite3
import time
from collections.abc import Sequence
from contextlib import closing
from functools import cache
from pathlib import Path
from typing import Any

import yaml

from esg import llm, paths

PATH = paths.DATA / "app" / "answers.sqlite"
ROLES = ("qa_answer", "qa_understand", "qa_graph")
SCHEMA = """
create table if not exists answers (
    key text primary key,
    at text not null,
    question text not null,
    doc_ids text not null,
    type text not null,
    answer blob not null
)"""


def wanted() -> bool:
    """Whether answers are kept (configs/models.yaml `answer_cache.use`, on by default)."""
    config = yaml.safe_load(llm.MODELS.read_text(encoding="utf-8")) or {}
    return bool((config.get("answer_cache") or {}).get("use", True))


def fingerprint(
    doc_ids: Sequence[str], chunk_dir: Path = paths.CHUNKS, db_path: Path = paths.DB
) -> str:
    """Everything an answer depends on besides its question and reports."""
    from esg import numbers
    from esg.extraction import schema
    from esg.indexing import chunks, index, rerank, retrieval
    from esg.ingestion import manifest
    from esg.qa import answer, flow, graph, understand, verify
    from esg.stages import code_fingerprint
    from esg.storage import queries
    from esg.summarization import check

    digest = hashlib.sha256(llm.MODELS.read_bytes())
    for role in ROLES:
        settings = llm.model_config(role)
        for key in sorted(k for k in settings if k.endswith("prompt")):
            digest.update((llm.PROMPTS / settings[key]).read_bytes())
    answering = (answer, graph, understand, flow)
    checking = (verify, numbers, check)
    searching = (chunks, index, retrieval, rerank)
    reading = (queries, schema, manifest)
    digest.update(code_fingerprint(*answering, *checking, *searching, *reading).encode())
    catalogue = (paths.MANIFEST, paths.UPLOAD_MANIFEST, paths.COMPANIES, paths.UPLOAD_COMPANIES)
    for path in (paths.KPI_SCHEMA, *catalogue):
        digest.update(path.read_bytes() if path.exists() else b"none")
    for doc_id in sorted(doc_ids):
        meta = chunk_dir / f"{doc_id}.meta.json"
        digest.update(meta.read_bytes() if meta.exists() else b"no index")
    if db_path.exists():
        stat = db_path.stat()
        digest.update(f"{stat.st_size}:{stat.st_mtime_ns}".encode())
    return digest.hexdigest()


def key(question: str, doc_ids: Sequence[str], print_: str) -> str:
    plain = " ".join(question.casefold().split())
    return hashlib.sha256(json.dumps([plain, sorted(doc_ids), print_]).encode()).hexdigest()


@cache
def _serde() -> Any:
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

    from esg.qa import memory

    return JsonPlusSerializer(allowed_msgpack_modules=memory.TYPES)


def lookup(
    question: str, doc_ids: Sequence[str], path: Path | None = None, print_: str | None = None
) -> Any | None:
    """The answer kept for this question and these reports, if any, its seconds the lookup's."""
    path = path or PATH
    if not path.exists():
        return None
    start = time.perf_counter()
    print_ = print_ or fingerprint(doc_ids)
    with closing(sqlite3.connect(path)) as db:
        db.execute(SCHEMA)
        row = db.execute(
            "select type, answer from answers where key = ?", (key(question, doc_ids, print_),)
        ).fetchone()
    if row is None:
        return None
    try:
        kept = _serde().loads_typed((row[0], row[1]))
    except Exception:  # an answer kept before its types changed: answer the question again
        return None
    # the serializer gives tuples back as lists: the answer's own tuples are tuples again
    tuples = {
        f.name: tuple(value)
        for f in dataclasses.fields(kept)
        if isinstance(value := getattr(kept, f.name), list)
    }
    return dataclasses.replace(kept, seconds=round(time.perf_counter() - start, 3), **tuples)


def keep(
    question: str,
    doc_ids: Sequence[str],
    result: Any,
    path: Path | None = None,
    print_: str | None = None,
) -> None:
    """Keep an answer whose output parsed."""
    if not getattr(result, "valid", True):
        return
    path = path or PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    kind, blob = _serde().dumps_typed(result)
    row = (
        key(question, doc_ids, print_ or fingerprint(doc_ids)),
        time.strftime("%Y-%m-%dT%H:%M:%S"),
        question,
        json.dumps(sorted(doc_ids)),
        kind,
        blob,
    )
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(SCHEMA)
        db.execute("insert or replace into answers values (?, ?, ?, ?, ?, ?)", row)
