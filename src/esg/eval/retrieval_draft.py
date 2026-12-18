"""Draft a retrieval test set over many reports, for a jury to check
(`python -m esg.eval.retrieval_draft`).

The pilot's gold set has 50 questions, all on one report, so a retriever change that moves one
question moves its scores by 0.02 and says nothing about other layouts. This set spreads its
questions over every report of the corpus, two from the running text and one from a table row
each.

For each report a seeded sample of its indexed chunks (past the opening pages, of a useful length,
not an index of disclosures) goes to the drafting model one at a time, which writes the question
a reader would ask that the chunk answers, the same question in a reader's own words, and the
facts an answer must hold (`prompts/retrieval_draft_v1.md`). Code keeps a draft only when every
fact stands in the chunk character for character. Its evidence is the chunk's elements that hold a
fact. The questions name their company and year, so the set also tests finding the right report
among all of them; each keeps its report as `scope`.

`--verify` then gives every question with the text of its evidence to a jury of three model
families (`esg.eval.reference_jury`); a question stays when two of three find its facts on the
evidence and answering it. The verdicts are written beside the set (`<name>.jury.md`) and the set
is marked verified.

    uv run python -m esg.eval.retrieval_draft              # draft eval/retrieval/reports25.yaml
    uv run python -m esg.eval.retrieval_draft --verify     # the jury keeps what it confirms
"""

from __future__ import annotations

import argparse
import random
import re
import sys
import textwrap
from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel

from esg import paths, viewer
from esg.eval import reference_jury
from esg.extraction import llm
from esg.indexing import index
from esg.indexing.chunks import Chunk, n_words
from esg.ingestion.manifest import display_name, load_reports
from esg.parsing.parse import select_docs

PROMPT = "retrieval_draft_v1.md"
NAME = "reports25"
SEED = 25
PER_REPORT = {"text": 2, "row": 1}
TRIES = 4  # chunks offered per wanted question before the report gives fewer
FIRST_PAGE = 4  # covers, contents and letters come first
WORDS = (40, 400)  # a text chunk shorter says too little, a longer one is a whole section
INDEX_LIKE = re.compile(r"\b(?:GRI|SASB|TCFD|IFRS|ESRS)\s?[A-Z\d-]{2,}", re.IGNORECASE)


class Draft(BaseModel):
    usable: bool
    type: Literal["narrative", "target", "numeric_table", "entity", ""] = ""
    question: str = ""
    paraphrase: str = ""
    key_facts: list[str] = []


def candidates(chunks: list[Chunk], kind: str, rng: random.Random) -> list[Chunk]:
    """The report's chunks of one kind (running text or table row) a question can come from, in a
    seeded random order."""
    out = []
    for c in chunks:
        if min(c.pages) < FIRST_PAGE or (c.row is None) != (kind == "text"):
            continue
        if len(INDEX_LIKE.findall(c.text)) > 1:  # a GRI or SASB index lists, it does not say
            continue
        if kind == "text" and not WORDS[0] <= n_words(c.text) <= WORDS[1]:
            continue
        if kind == "row" and not re.search(r"\d", c.text):
            continue
        out.append(c)
    rng.shuffle(out)
    return out


def prompt(chunk: Chunk, report: Any) -> str:
    text = (llm.PROMPTS / PROMPT).read_text(encoding="utf-8")
    fills = {
        "company": display_name(report.company),
        "title": report.report_title,
        "year": str(report.coverage_fiscal_year),
        "page": ", ".join(map(str, chunk.pages)),
        "passage": chunk.text,
    }
    for key, value in fills.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def checked(draft: Draft | None, chunk: Chunk) -> bool:
    """A draft whose facts all stand in its chunk as written."""
    if draft is None or not draft.usable or not draft.question or not draft.paraphrase:
        return False
    facts = [f.strip() for f in draft.key_facts if f.strip()]
    return 1 <= len(facts) <= 3 and all(f in chunk.text for f in facts)


def evidence(chunk: Chunk, facts: list[str], elements: dict[str, dict]) -> list[str]:
    """The chunk's elements that hold a fact, as "doc_id page element_id" (all of them when the
    facts only meet across elements, as a row chunk's label and value do)."""
    places = []
    for element_id in chunk.element_ids:
        element = elements.get(element_id, {})
        if any(f in element.get("text", "") for f in facts):
            places.append(f"{chunk.doc_id} {element.get('page', chunk.pages[0])} {element_id}")
    return places or [f"{chunk.doc_id} {chunk.pages[0]} {e}" for e in chunk.element_ids]


def draft_report(doc_id: str, report: Any, ask: Any, config: dict[str, Any]) -> list[dict]:
    chunks = index.load_chunks([doc_id])
    elements = {e["element_id"]: e for e in viewer.read_clean(doc_id)[0]}
    rng = random.Random(f"{SEED}:{doc_id}")
    out = []
    for kind, wanted in PER_REPORT.items():
        made = 0
        for chunk in candidates(chunks, kind, rng)[: TRIES * wanted]:
            if made == wanted:
                break
            draft = ask(prompt(chunk, report), Draft, config)
            if not checked(draft, chunk):
                continue
            facts = [f.strip() for f in draft.key_facts if f.strip()]
            out.append({
                "type": draft.type or ("numeric_table" if kind == "row" else "narrative"),
                "scope": [doc_id],
                "question": draft.question.strip(),
                "paraphrase": draft.paraphrase.strip(),
                "key_facts": facts,
                "evidence": [evidence(chunk, facts, elements)],
            })  # fmt: skip
            made += 1
    return out


def draft(doc_ids: list[str], ask: Any = llm.ask) -> dict[str, Any]:
    reports = {r.doc_id: r for r in load_reports()}
    config = llm.model_config("kpi_mapper") | {"num_predict": 600}
    questions: list[dict] = []
    for doc_id in doc_ids:
        made = draft_report(doc_id, reports[doc_id], ask, config)
        print(f"{doc_id}: {len(made)} questions", flush=True)
        questions += made
    for n, q in enumerate(questions, start=1):
        q["id"] = f"s{n:02d}"
    order = ("id", "type", "scope", "question", "paraphrase", "key_facts", "evidence")
    return {
        "name": NAME,
        "status": "draft",
        "scope": doc_ids,
        "questions": [{key: q[key] for key in order} for q in questions],
    }


HEADER = """\
# Retrieval test set over the 25 reports: two questions from each report's running text and one
# from a table row, drafted by a model from a seeded sample of the indexed chunks
# (python -m esg.eval.retrieval_draft). Each question names its company and year and keeps its
# report as `scope`; `paraphrase` asks the same in a reader's words. key_facts are copied from the
# chunk; evidence lists its elements that hold them.
{status}
"""


def write(data: dict[str, Any], path: Path, status: str) -> None:
    body = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)
    note = textwrap.fill(status, width=98, initial_indent="# ", subsequent_indent="# ")
    path.write_text(HEADER.format(status=note) + body, encoding="utf-8")


def verify(path: Path, ask: Any = llm.ask) -> tuple[dict[str, Any], list[str]]:
    """The set with only the questions the jury confirmed, and the audit's lines."""
    kept, lines = reference_jury.review(path, ask=ask)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    total = len(data["questions"])
    data["questions"] = [q for q in data["questions"] if q["id"] in set(kept)]
    data["status"] = "verified"
    lines.insert(2, f"Passed: {len(kept)} of {total}.\n")
    return data, lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Draft a retrieval set over many reports.")
    parser.add_argument("--verify", action="store_true", help="have the jury check the set")
    parser.add_argument("--docs", nargs="+", metavar="DOC_ID", help="default: active_docs")
    args = parser.parse_args(argv)
    path = paths.EVAL / "retrieval" / f"{NAME}.yaml"
    llm.USAGE.clear()
    if args.verify:
        total = len(yaml.safe_load(path.read_text(encoding="utf-8"))["questions"])
        data, lines = verify(path)
        path.with_suffix(".jury.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        status = (
            f"A jury of three model families confirmed each question's facts on its evidence "
            f"(2 of 3, {NAME}.jury.md, {date.today().isoformat()}); {len(data['questions'])} of"
            f" {total} passed, the others were dropped."
        )
        write(data, path, status)
    else:
        data = draft(select_docs(["--docs", *args.docs] if args.docs else []))
        write(data, path, "Not checked yet: run with --verify.")
    cost = llm.usage_metrics().get("usage_cost_usd", 0)
    print(f"{path}: {len(data['questions'])} questions, ${cost:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
