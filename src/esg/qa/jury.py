"""Ask a jury of three model families whether an answer of the app holds (T180).

Each answer the app gives is kept with the passages and facts the answering model read (`keep`,
in data/app/jury.sqlite, not versioned). Asked about it (`judge`), each juror that
configs/models.yaml `qa_jury` names (GPT, Gemini, Claude) splits the answer into claims and says,
with its reason, whether that text supports each, whether the answer addresses the question and
what is wrong. A verdict holds when two of the three agree. The judging is E19's:
prompts/qa_jury_v1.md is its qa_judge_v1 with the injection guard of T173.

A verdict all three jurors gave is kept under a key of the prompt, the jurors, the question, the
answer and its text, so asking about the same answer again costs nothing. One with a juror
missing is not kept, so asking again fills it. An answer kept longer than KEEP_DAYS is dropped;
delete the file to empty it. `asked` lists the answers the jury was asked about, for the app's
Evaluation page.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import time
import uuid
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from esg import paths
from esg.extraction import llm

PATH = paths.DATA / "app" / "jury.sqlite"
ROLE = "qa_jury"
KEEP_DAYS = 30  # an answer is kept this long for the jury to be asked about it
SCHEMA = """
create table if not exists answers (
    id text primary key,
    at text not null,
    question text not null,
    answer text not null,
    found integer not null,
    doc_ids text not null,
    system text not null,
    context text not null
);
create table if not exists verdicts (
    key text primary key,
    at text not null,
    verdict text not null
)"""

Ask = Callable[[str, type[BaseModel], dict[str, Any]], Any]


class ClaimVerdict(BaseModel):
    claim: str
    verdict: Literal["supported", "not_supported"]
    reason: str = ""


class Judgment(BaseModel):
    claims: list[ClaimVerdict]
    faithfulness: Literal["supported", "partly", "not_supported"]
    relevancy: Literal["relevant", "partial", "irrelevant"]
    problem: str = ""


@dataclass(frozen=True)
class Kept:
    """An answer as the jury reads it: the question it answered and what it was given."""

    id: str
    question: str  # as understood: standalone, so a follow-up reads as the question it stands for
    answer: str
    found: bool
    doc_ids: tuple[str, ...]
    system: str  # chain (one report) or graph (several)
    context: str  # the passages and facts, as the answering model read them


def settings() -> dict[str, Any]:
    return llm.models()[ROLE]


def juror_config(model: str, role: Mapping[str, Any]) -> dict[str, Any]:
    left_out = ("models", "prompt", "max_context_chars")
    return {k: v for k, v in role.items() if k not in left_out} | {"model": model}


def short(model: str) -> str:
    """openrouter:openai/gpt-6.2-sol -> gpt-6.2-sol"""
    return model.split("/")[-1].split(":")[-1]


def header(doc_ids: Sequence[str], system: str) -> str:
    """The reports' lines the answering model was given, so a juror does not take a report's
    fiscal year or period for a claim the passages do not support."""
    if system == "graph":
        from esg.qa.graph import report_lines

        return report_lines(doc_ids)
    from esg.qa.answer import report_line, report_name, report_period

    if len(doc_ids) == 1:
        return report_line(doc_ids[0])
    return "\n".join(f"- {report_name(d)}: {report_period(d)}" for d in doc_ids)


def build_prompt(kept: Kept, role: Mapping[str, Any]) -> str:
    text = (llm.PROMPTS / role["prompt"]).read_text(encoding="utf-8")
    context = kept.context.strip()
    limit = int(role.get("max_context_chars", 24000))
    if len(context) > limit:
        context = context[:limit] + "\n... [truncated]"
    context = f"### Reports in scope\n{header(kept.doc_ids, kept.system)}\n\n{context}"
    fills = {
        "question": kept.question,
        "found": "true" if kept.found else "false",
        "answer": kept.answer.strip() or "(empty)",
        "context": context,
    }
    for key, value in fills.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def connect(path: Path | None) -> sqlite3.Connection:
    path = PATH if path is None else path
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    return con


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def keep(
    question: str,
    answer: str,
    found: bool,
    doc_ids: Sequence[str],
    system: str,
    context: str,
    path: Path | None = None,
) -> str:
    """Keep an answer for the jury; its id. Answers older than KEEP_DAYS are dropped."""
    answer_id = uuid.uuid4().hex
    row = (answer_id, now(), question, answer, int(bool(found)), json.dumps(list(doc_ids)),
           system, context)  # fmt: skip
    cut = (datetime.now(UTC) - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
    with closing(connect(path)) as con, con:
        con.execute("delete from answers where at < ?", (cut,))
        con.execute("insert into answers values (?, ?, ?, ?, ?, ?, ?, ?)", row)
    return answer_id


def kept(answer_id: str, path: Path | None = None) -> Kept | None:
    with closing(connect(path)) as con:
        row = con.execute(
            "select id, question, answer, found, doc_ids, system, context from answers"
            " where id = ?",
            (answer_id,),
        ).fetchone()
    if row is None:
        return None
    id_, question, answer, found, doc_ids, system, context = row
    return Kept(id_, question, answer, bool(found), tuple(json.loads(doc_ids)), system, context)


def key(found: Kept, role: Mapping[str, Any]) -> str:
    """What a verdict depends on: the prompt, the jurors and their settings, and the answer."""
    prompt = (llm.PROMPTS / role["prompt"]).read_text(encoding="utf-8")
    parts = [prompt, dict(role), found.question, found.answer, found.found, list(found.doc_ids),
             found.system, found.context]  # fmt: skip
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def majority(said: Sequence[str], levels: tuple[str, str, str], votes: int = 2) -> str | None:
    """The first level `votes` jurors reach, counting a better level as also the next one;
    None with fewer than `votes` jurors."""
    if len(said) < votes:
        return None
    counts = Counter(said)
    if counts[levels[0]] >= votes:
        return levels[0]
    if counts[levels[0]] + counts[levels[1]] >= votes:
        return levels[1]
    return levels[2]


def summarize(jurors: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    faith = [j["faithfulness"] for j in jurors.values()]
    relevancy = [j["relevancy"] for j in jurors.values()]
    return {
        "faithfulness": majority(faith, ("supported", "partly", "not_supported")),
        "relevancy": majority(relevancy, ("relevant", "partial", "irrelevant")),
        "unanimous": len(set(faith)) == 1 and len(set(relevancy)) == 1,
    }


def verdict_of(found: Kept, path: Path | None = None) -> dict[str, Any] | None:
    """The verdict kept for this answer, without asking the jury; None when it was not asked."""
    with closing(connect(path)) as con:
        row = con.execute(
            "select verdict, at from verdicts where key = ?", (key(found, settings()),)
        ).fetchone()
    if row is None:
        return None
    return json.loads(row[0]) | {"answer_id": found.id, "cached": True, "at": row[1]}


def asked(path: Path | None = None) -> list[dict[str, Any]]:
    """The app's answers the jury was asked about and still kept, newest first, each with its
    verdict; an answer kept twice with the same text is listed once (for the Evaluation page)."""
    role = settings()
    with closing(connect(path)) as con:
        rows = con.execute(
            "select id, at, question, answer, found, doc_ids, system, context from answers"
            " order by at desc"
        ).fetchall()
        verdicts = {k: (at, v) for k, at, v in con.execute("select key, at, verdict from verdicts")}
    out, seen = [], set()
    for id_, _, question, answer, found, doc_ids, system, context in rows:
        kept_answer = Kept(id_, question, answer, bool(found), tuple(json.loads(doc_ids)), system,
                           context)  # fmt: skip
        k = key(kept_answer, role)
        if k in seen or k not in verdicts:
            continue
        seen.add(k)
        at, verdict = verdicts[k]
        given = json.loads(verdict)
        out.append({
            "answer_id": id_, "at": at, "question": question, "answer": answer,
            "doc_ids": list(kept_answer.doc_ids), "system": system,
            "faithfulness": given.get("faithfulness"), "relevancy": given.get("relevancy"),
            "unanimous": given.get("unanimous", False), "jurors": given.get("jurors", {}),
            "cost_usd": given.get("cost_usd"),
        })  # fmt: skip
    return out


def judge(found: Kept, ask: Ask | None = None, path: Path | None = None) -> dict[str, Any]:
    """Ask every juror about the answer at once. A juror whose call fails is left out and named
    in `failed`; with fewer than two jurors there is no verdict."""
    role = settings()
    asker = ask or llm.ask
    prompt = build_prompt(found, role)

    def one(model: str) -> tuple[str, dict[str, Any] | None, str]:
        try:
            reply = asker(prompt, Judgment, juror_config(model, role))
        except Exception as e:  # one juror's failure must not lose the others' verdicts
            print(f"jury: {short(model)}: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
            return model, None, f"{type(e).__name__}: {str(e)[:200]}"
        if reply is None:
            return model, None, "its reply did not parse"
        return model, reply.model_dump(), ""

    spent, start = llm.USAGE["cost_usd"], time.perf_counter()
    results = llm.in_parallel(one, role["models"], workers=len(role["models"]))
    jurors = {short(m): j for m, j, _ in results if j is not None}
    verdict = summarize(jurors) | {
        "jurors": jurors,
        "failed": {short(m): why for m, j, why in results if j is None},
        "complete": len(jurors) == len(role["models"]),
        # what the app's calls cost while the jury sat: this verdict's cost, unless questions
        # were answered at the same time
        "cost_usd": round(llm.USAGE["cost_usd"] - spent, 4),
        "seconds": round(time.perf_counter() - start, 1),
    }
    if verdict["complete"]:
        with closing(connect(path)) as con, con:
            con.execute(
                "insert or replace into verdicts values (?, ?, ?)",
                (key(found, role), now(), json.dumps(verdict, ensure_ascii=False)),
            )
    return verdict | {"answer_id": found.id, "cached": False}
