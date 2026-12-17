"""A jury check of an evaluation set's reference facts against the report pages they come from
(`python -m esg.eval.reference_jury`).

Sets drafted from the pipeline's own store (targets, entities, KPI values) or by a model are not
trusted as they are: each answerable question's facts (`key_facts`, `any_of_facts`, `amounts`,
`changes`) go with the text of its evidence to a jury of three model families (GPT, Gemini,
Claude). A question passes when two of three find every fact supported and the facts answering
the question. Evidence is "doc_id page" (the page's text, multi-hop set) or "doc_id page
element_id" (that element's text, retrieval sets), read from the clean output. The verdicts are
written to `<set>.jury.md`; the jury shows facts true on their pages, not that a list such as
"which companies" is complete.

    uv run python -m esg.eval.reference_jury eval/agent/esg5_multihop.yaml
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel

from esg import viewer
from esg.eval.summary import JURY, jury_config, short
from esg.extraction import llm

PROMPT = "reference_jury_v1.md"
PAGE_CHARS = 20000  # of one evidence page: an index page ran to 10,000 (6,000 cut AMD's SBTi)

Ask = Callable[[Any, type[BaseModel], dict[str, Any]], Any]


class Check(BaseModel):
    fact: str
    verdict: Literal["supported", "contradicted", "not_found"]


class Verdict(BaseModel):
    checks: list[Check]
    answers_question: bool


def facts_of(q: dict[str, Any]) -> list[str]:
    """The facts a correct answer must contain, as the jury reads them."""
    out = [str(f) for f in q.get("key_facts") or []]
    out += ["one of: " + " / ".join(map(str, g)) for g in q.get("any_of_facts") or []]
    out += ["the value " + " (or ".join(f"{v:g}" for v in g) + ")" * (len(g) - 1)
            for g in q.get("amounts") or []]  # fmt: skip
    out += [f"a change of {c:+g}%" for c in q.get("changes") or []]
    return out


def places(q: dict[str, Any]) -> list[str]:
    """Each evidence location as text: groups (retrieval sets) are flattened, in order."""
    out: list[str] = []
    for item in q.get("evidence") or []:
        out += [str(i) for i in item] if isinstance(item, list) else [str(item)]
    return list(dict.fromkeys(out))


def evidence_text(where: Sequence[str], cache: dict[str, list[dict]]) -> str:
    blocks = []
    for place in where:
        parts = place.split()
        doc_id, page = parts[0], int(parts[1])
        if doc_id not in cache:
            cache[doc_id] = viewer.read_clean(doc_id)[0]
        elements = [e for e in cache[doc_id] if e.get("page") == page]
        if len(parts) > 2:  # one element
            elements = [e for e in elements if e.get("element_id") == parts[2]]
        text = "\n".join(e.get("text", "").strip() for e in elements if e.get("text"))
        blocks.append(f"[{place}]\n{text[:PAGE_CHARS]}")
    return "\n\n".join(blocks)


def judge(q: dict[str, Any], text: str, juror: str, ask: Ask) -> Verdict | None:
    prompt = (llm.PROMPTS / PROMPT).read_text(encoding="utf-8")
    fills = {"question": q["question"], "facts": "\n".join(f"- {f}" for f in facts_of(q)),
             "pages": text}  # fmt: skip
    for key, value in fills.items():
        prompt = prompt.replace("{{" + key + "}}", value)
    return ask(prompt, Verdict, jury_config(juror))


def passes(verdicts: Sequence[Verdict | None], hints: bool = False) -> int:
    """How many jurors found every fact supported and, unless the facts are only `hints` that
    evidence must hold (a retrieval set), the facts answering the question."""
    return sum(
        1 for v in verdicts
        if v is not None and (hints or v.answers_question) and v.checks
        and all(c.verdict == "supported" for c in v.checks)
    )  # fmt: skip


def review(path: Path, ask: Ask = llm.ask, hints: bool = False) -> tuple[list[str], list[str]]:
    """The ids that pass and the audit's lines."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    cache: dict[str, list[dict]] = {}
    kept, lines = [], [f"# Jury check of {path.name}, {date.today().isoformat()}", ""]
    for q in data["questions"]:
        where = places(q)
        if not where:
            kind = q.get("category") or q.get("type")
            lines.append(f"- {q['id']}: no evidence, not checked ({kind})")
            kept.append(q["id"])
            continue
        text = evidence_text(where, cache)
        jobs = [(q, text, juror) for juror in JURY]
        verdicts = llm.in_parallel(lambda job: judge(job[0], job[1], job[2], ask), jobs, len(JURY))
        n = passes(verdicts, hints)
        lines.append(f"## {q['id']}: {q['question']}")
        for juror, v in zip(JURY, verdicts, strict=True):
            if v is None:
                lines.append(f"- {short(juror)}: no verdict")
                continue
            detail = "; ".join(f"{c.fact}: {c.verdict}" for c in v.checks)
            lines.append(f"- {short(juror)}: answers {v.answers_question} · {detail}")
        lines.append(f"- **{'passed' if n >= 2 else 'failed'}** ({n} of {len(JURY)})\n")
        if n >= 2:
            kept.append(q["id"])
    return kept, lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a set's reference facts with a jury.")
    parser.add_argument("path", type=Path, help="a set's YAML, e.g. eval/agent/esg5_multihop.yaml")
    parser.add_argument(
        "--hints", action="store_true",
        help="the facts are strings the evidence must hold (a retrieval set), not an answer",
    )  # fmt: skip
    args = parser.parse_args(argv)
    llm.USAGE.clear()
    kept, lines = review(args.path, hints=args.hints)
    total = len(yaml.safe_load(args.path.read_text(encoding="utf-8"))["questions"])
    cost = llm.usage_metrics().get("usage_cost_usd", 0)
    lines.insert(2, f"Passed: {len(kept)} of {total} (without evidence: not checked).\n")
    audit = args.path.with_suffix(".jury.md")
    audit.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{args.path}: {len(kept)} of {total} passed, jury ${cost:.3f}, audit {audit}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
