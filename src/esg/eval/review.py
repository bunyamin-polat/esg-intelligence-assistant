"""A second look at the hand-made gold sets: two strong models from other families than the one
that drafted them review every gold item and list what looks wrong (`python -m esg.eval.review`).

The gold sets were drafted by one model and checked by one person, so their mistakes are not
measured anywhere. Each reviewer reads the source text with the annotation:
- NER: a page's elements and the entities annotated on it (eval/ner);
- KPI: the tables of a gold file's pages and its values (eval/kpi);
- QA: a question, its reference answer and the text it cites (eval/qa).

Nothing is changed. The findings are written to a report, those both reviewers raised first:
the person who owns the gold sets decides on each. Runs are logged to MLflow (experiment
`gold_review`) with their tokens and cost.
"""

from __future__ import annotations

import argparse
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, create_model

from esg import paths
from esg.extraction import llm

REVIEWERS = ("openrouter:openai/gpt-6.2-astra", "openrouter:google/gemini-4-argon")
EXPERIMENT = "gold_review"
KINDS = {
    "ner": ("missing_entity", "not_an_entity", "wrong_label", "wrong_boundary"),
    "kpi": ("wrong_value", "wrong_metric", "wrong_unit", "missing_value", "other"),
    "qa": ("wrong_answer", "incomplete_answer", "wrong_evidence", "ambiguous_question",
           "paraphrase_changes_meaning", "other"),
}  # fmt: skip


@dataclass(frozen=True)
class Item:
    """One review request: a gold set, a report, what is reviewed and the filled prompt."""

    kind: str  # ner · kpi · qa
    doc_id: str
    name: str  # page 29 · the KPI file · q07
    prompt: str


def output_model(kind: str) -> type[BaseModel]:
    finding = create_model(
        "Finding",
        kind=(Literal[KINDS[kind]], ...),  # type: ignore[valid-type]
        item=(str, ...),
        element_id=(str, ...),
        suggestion=(str, ...),
        reason=(str, ...),
    )
    return create_model("Review", findings=(list[finding], ...))


def fill(prompt_file: str, **fills: str) -> str:
    text = (paths.ROOT / "prompts" / prompt_file).read_text(encoding="utf-8")
    for key, value in fills.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def guideline_rules() -> str:
    """The NER guidelines' scope and boundary rules, as the annotator had them."""
    text = (paths.EVAL / "ner" / "GUIDELINES.md").read_text(encoding="utf-8")
    keep = [s for s in re.split(r"\n(?=## )", text) if s.startswith(("## Scope", "## Boundaries"))]
    return "\n\n".join(keep)


def ner_items() -> Iterator[Item]:
    from esg import viewer
    from esg.eval.ner import GOLD_DIR, in_scope, load_gold
    from esg.ner.extractors import company_name, config

    labels = "\n".join(f"- {k}: {v}" for k, v in config()["labels"].items())
    rules = guideline_rules()
    for path in sorted(GOLD_DIR.glob("*.yaml")):
        gold = load_gold(path.stem)
        elements = in_scope(gold, viewer.read_clean(gold.doc_id)[0])
        for page in sorted({e["page"] for e in elements}):
            on_page = [e for e in elements if e["page"] == page]
            ids = {e["element_id"] for e in on_page}
            annotation = [
                f"{element_id} · {text} · {label}"
                for element_id, names in gold.entities.items()
                if element_id in ids
                for text, label in names
            ]
            prompt = fill(
                "gold_review_ner_v1.md",
                company=company_name(gold.doc_id),
                rules=rules,
                labels=labels,
                elements="\n".join(f"[{e['element_id']}] {e['text']}" for e in on_page),
                annotation="\n".join(annotation) or "(no entities annotated on this page)",
            )
            yield Item("ner", gold.doc_id, f"page {page}", prompt)


def kpi_items() -> Iterator[Item]:
    from esg import viewer
    from esg.extraction.schema import load_schema
    from esg.ner.extractors import company_name

    schema = load_schema()
    metrics = "\n".join(f"- {key}: {m.name}" for key, m in schema.metrics.items())
    for path in sorted((paths.EVAL / "kpi").glob("*.yaml")):
        text = path.read_text(encoding="utf-8")
        raw = yaml.safe_load(text)
        pages = raw.get("pages") or sorted({o["page"] for o in raw["observations"]})
        header = "\n".join(line[2:] for line in text.splitlines() if line.startswith("# "))
        tables = [
            f"(p. {e['page']}, {e['element_id']})\n{e['text']}"
            for e in viewer.read_clean(raw["doc_id"])[0]
            if e["type"] == "table" and e["page"] in pages
        ]
        gold = [
            f"{o['metric']} · {o['fiscal_year']} · {o['value']} · {o.get('unit')} · p. {o['page']}"
            f" · {o.get('label', '')}"
            for o in raw["observations"]
        ]
        prompt = fill(
            "gold_review_kpi_v1.md",
            company=company_name(raw["doc_id"]),
            rules=header,
            metrics=metrics,
            tables="\n\n".join(tables),
            gold="\n".join(gold),
        )
        yield Item("kpi", raw["doc_id"], path.name, prompt)


def qa_items(origins: tuple[str, ...] | None = None) -> Iterator[Item]:
    """Each QA question with its answer and evidence; only those of `origins` when given."""
    from esg import viewer
    from esg.ner.extractors import company_name

    for path in sorted((paths.EVAL / "qa").glob("*.yaml")):
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        text_of = {e["element_id"]: e for e in viewer.read_clean(raw["doc_id"])[0]}
        for q in raw["questions"]:
            if origins and q.get("origin", "hand") not in origins:
                continue
            cited = [
                f"(p. {where.split()[0]}) {text_of[where.split()[1]]['text']}"
                for group in q.get("evidence") or []
                for where in group
                if where.split()[1] in text_of
            ]
            answer = {k: q.get(k) for k in ("type", "answer", "value", "unit", "key_facts")}
            prompt = fill(
                "gold_review_qa_v1.md",
                company=company_name(raw["doc_id"]),
                question=f"{q['question']}\nParaphrase: {q.get('paraphrase') or '(none)'}",
                answer=yaml.safe_dump(answer, allow_unicode=True, sort_keys=False),
                evidence="\n\n".join(cited) or "(the question has no evidence: it is unanswerable)",
            )
            yield Item("qa", raw["doc_id"], q["id"], prompt)


SETS = {"ner": ner_items, "kpi": kpi_items, "qa": qa_items}


def review(item: Item, reviewer: str, ask: Any = None) -> list[dict[str, Any]]:
    """The findings of one reviewer on one item (none when the answer does not parse)."""
    ask = ask or llm.ask
    config = {"model": reviewer, "temperature": 0, "seed": 42, "num_predict": 4000,
              "reasoning_effort": "medium"}  # fmt: skip
    answer = ask(item.prompt, output_model(item.kind), config)
    if answer is None:
        return [{"kind": "unparsed", "item": "", "element_id": "", "suggestion": "",
                 "reason": "the reviewer's answer did not parse"}]  # fmt: skip
    return [f.model_dump() for f in answer.findings]


def key(finding: dict[str, Any]) -> tuple:
    """What two reviewers point at when they raise the same point."""
    item = " ".join(finding["item"].casefold().split())
    if finding["set"] == "qa":
        return (finding["set"], finding["doc_id"], finding["where"])
    return (finding["set"], finding["doc_id"], finding["element_id"], item)


def report(findings: list[dict[str, Any]], reviewers: tuple[str, ...]) -> str:
    """Markdown, the points both reviewers raised first, then those only one raised."""
    by_key: dict[tuple, list[dict]] = {}
    for f in findings:
        if f["kind"] != "unparsed":
            by_key.setdefault(key(f), []).append(f)
    both = [fs for fs in by_key.values() if len({f["reviewer"] for f in fs}) > 1]
    one = [fs for fs in by_key.values() if len({f["reviewer"] for f in fs}) == 1]
    several = "both reviewers" if len(reviewers) == 2 else "two or more reviewers"
    lines = [f"# Gold review, {date.today().isoformat()}", "",
             "Reviewers: " + ", ".join(r.removeprefix(llm.OPENROUTER) for r in reviewers) + ".",
             "Nothing was changed: each point needs a person's decision.", ""]  # fmt: skip
    for title, groups in ((f"Raised by {several}", both), ("Raised by one reviewer", one)):
        lines += [f"## {title} ({len(groups)})", ""]
        for fs in sorted(groups, key=lambda fs: key(fs[0])):
            f = fs[0]
            where = f"{f['doc_id']} · {f['where']}" + (
                f" · {f['element_id']}" if f["element_id"] else ""
            )
            lines.append(f"- **{f['set'].upper()}** {where} · `{f['item']}` · {f['kind']}")
            for g in fs:
                who = g["reviewer"].removeprefix(llm.OPENROUTER).split("/")[-1]
                lines.append(f"  - {who}: {g['reason']} → {g['suggestion']}")
        lines.append("")
    unparsed = sum(f["kind"] == "unparsed" for f in findings)
    if unparsed:
        lines.append(f"{unparsed} answers did not parse and are left out.")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Have two models review the gold sets.")
    parser.add_argument("--sets", nargs="+", choices=sorted(SETS), default=sorted(SETS))
    parser.add_argument("--reviewers", nargs="+", default=list(REVIEWERS))
    parser.add_argument("--out", type=Path, required=True, help="the Markdown report to write")
    parser.add_argument("--no-mlflow", action="store_true", help="write the report only")
    parser.add_argument(
        "--origin", nargs="+", help="QA: only questions of these origins (hand · kpi_gold · jury)"
    )
    args = parser.parse_args(argv)
    origins = tuple(args.origin) if args.origin else None
    items = [item for s in args.sets for item in (qa_items(origins) if s == "qa" else SETS[s]())]
    findings, usage = [], {}
    for reviewer in args.reviewers:
        llm.USAGE.clear()
        for item in items:
            for f in review(item, reviewer):
                findings.append(f | {"set": item.kind, "doc_id": item.doc_id,
                                     "where": item.name, "reviewer": reviewer})  # fmt: skip
            print(f"{reviewer} · {item.kind} · {item.doc_id} · {item.name}", flush=True)
        usage[reviewer] = llm.usage_metrics()
        print(f"{reviewer}: {usage[reviewer]}", flush=True)
    text = report(findings, tuple(args.reviewers))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    print(f"{len(findings)} findings -> {args.out}")
    if not args.no_mlflow:
        import os

        import mlflow

        default = f"sqlite:///{paths.ROOT / 'mlflow.db'}"
        mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", default))
        mlflow.set_experiment(EXPERIMENT)
        with mlflow.start_run(run_name="gold review " + " + ".join(args.reviewers)):
            mlflow.log_params({"reviewers": ",".join(args.reviewers), "sets": ",".join(args.sets),
                               "n_items": len(items)})  # fmt: skip
            for reviewer, metrics in usage.items():
                short = reviewer.removeprefix(llm.OPENROUTER).replace("/", "_")
                mlflow.log_metrics({f"{short}_{k}": v for k, v in metrics.items()})
            mlflow.log_metric("n_findings", len(findings))
            mlflow.log_text(text, "gold_review.md")
            mlflow.log_dict({"findings": findings}, "findings.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
