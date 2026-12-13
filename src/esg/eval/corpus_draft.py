"""Draft a set of questions across reports from the KPI store, and have a jury confirm its values
(`python -m esg.eval.corpus_draft`).

The questions compare the companies, follow one company across years, add values up, or ask
for what no report holds (a future year). Every number of an answer comes from the KPI store
(data/db/esg.db), from each company's latest report with values for its own year; code computes
the changes, unit conversions and sums, so no model drafts an answer. Only values without check
flags and on the GHG Protocol boundary are used.

The store is the pipeline's own reading, so it is not trusted as it is: `--verify` gives each
question's values, with the table they come from, to a jury of three model families (GPT,
Gemini, Claude). A question stays when two of three find every value on its table; the others
are dropped. The verdicts are written beside the set (`<name>.jury.md`), and the set is marked
verified. The questions keep `origin: kpi_store`.
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel

from esg import paths, viewer
from esg.eval.corpus import CORPUS_DIR, CorpusGold
from esg.eval.summary import JURY, jury_config, short
from esg.extraction import llm
from esg.extraction.schema import load_schema
from esg.ingestion.manifest import display_name
from esg.storage import queries

PROMPT = "corpus_values_jury_v1.md"
COMPARE = ("scope1", "scope2_market", "scope3", "scope2_location", "renewable_electricity_share",
           "water_withdrawal", "energy_consumption", "waste_generated")  # fmt: skip
TOTALS = ("scope1", "scope3")  # added up in tCO2e


def latest_reports(db_path: Path = paths.DB) -> dict[str, str]:
    """Each company's latest report that gives KPI values for its own year: company -> doc_id."""
    with queries.connect(db_path) as con:
        rows = con.execute(
            "SELECT d.company, d.doc_id, d.coverage_fiscal_year FROM documents d WHERE EXISTS ("
            " SELECT 1 FROM metric_observations m WHERE m.doc_id = d.doc_id"
            " AND m.fiscal_year = d.coverage_fiscal_year) AND d.doc_id NOT LIKE '%upload'"
        ).fetchall()
    best: dict[str, tuple[int, str]] = {}
    for company, doc_id, year in rows:
        if company not in best or year > best[company][0]:
            best[company] = (year, doc_id)
    return {company: doc_id for company, (_, doc_id) in sorted(best.items())}


def clean(value: dict[str, Any]) -> bool:
    """No check flags, on the GHG Protocol boundary, a value in the standard unit (0 is one)."""
    return (
        not value["flags"]
        and value["boundary"] == "ghg_protocol"
        and (value["value_std"] is not None)
    )


def latest_values(metric: str, reports: dict[str, str]) -> dict[str, dict[str, Any]]:
    """Each company's value of `metric` for its latest report's own year, if clean."""
    out = {}
    for company, doc_id in reports.items():
        series = queries.company_series(paths.DB, [doc_id], metric).get(company, {})
        if series:
            year = max(series)
            if clean(series[year]):
                out[company] = series[year] | {"year": year}
    return out


def place(value: dict[str, Any]) -> str:
    return f"{value['doc_id']} {value['page']} {value['element_id']}"


def cell(value: dict[str, Any]) -> str:
    """The value as its cell writes it, without a footnote marker."""
    return queries.written(value) or f"{value['value']:g}"


def written(value: dict[str, Any]) -> str:
    text, unit = cell(value), value["unit"] or ""
    shown = text if text.endswith(unit) else f"{text} {unit}"  # "58%" holds its unit
    return f"{shown} ({value['year']})"


def kpi(metric: str, schema: Any) -> str:
    """A KPI's name inside a sentence: "water withdrawal", "Scope 2 emissions (market-based)"."""
    name = schema.metrics[metric].name
    if ", " in name:
        name = name.replace(", ", " (", 1) + ")"
    return name if name.startswith("Scope") else name[0].lower() + name[1:]


def forms(value: dict[str, Any]) -> list[float]:
    """The value as the report writes it, and in the standard unit when that differs."""
    out = [float(value["value"])]
    if abs(value["value_std"] - value["value"]) > 1e-9:
        out.append(round(float(value["value_std"]), 3))
    return out


def names(companies: list[str]) -> str:
    shown = [display_name(c) for c in companies]
    return ", ".join(shown[:-1]) + f" and {shown[-1]}" if len(shown) > 1 else shown[0]


def compare_question(n: int, metric: str, values: dict[str, dict[str, Any]], schema: Any) -> dict:
    name = kpi(metric, schema)
    top = max(values, key=lambda c: values[c]["value_std"])  # the question asks for the highest
    companies = list(values)
    return {
        "id": f"c{n:02d}", "type": "compare", "origin": "kpi_store",
        "question": f"In its latest reporting year, which of {names(companies)} reported the"
                    f" highest {name}, and what were the values?",
        "answer": f"{display_name(top)}. " + "; ".join(
            f"{display_name(c)}: {written(values[c])}" for c in companies) + ".",
        "key_facts": [display_name(top)],
        "cells": [cell(values[c]) for c in companies],
        "amounts": [forms(values[c]) for c in companies],
        "evidence": [[place(values[c])] for c in companies],
    }  # fmt: skip


def trend_question(n: int, company: str, metric: str, doc_id: str, schema: Any) -> dict | None:
    series = queries.company_series(paths.DB, [doc_id], metric).get(company, {})
    years = sorted(y for y, v in series.items() if clean(v))
    if len(years) < 2 or not series[years[0]]["value_std"]:  # no change in % from zero
        return None
    first, last = (series[years[0]] | {"year": years[0]}), (series[years[-1]] | {"year": years[-1]})
    change = round((last["value_std"] / first["value_std"] - 1) * 100, 1)
    name = kpi(metric, schema)
    return {
        "id": f"t{n:02d}", "type": "trend", "origin": "kpi_store",
        "question": f"How did {display_name(company)}'s {name} change from {years[0]} to"
                    f" {years[-1]}, in percent?",
        "answer": f"From {written(first)} to {written(last)}: {change:+.1f}%.",
        "cells": [cell(v) for v in (first, last)],
        "changes": [change],
        "amounts": [forms(first), forms(last)],
        "evidence": [[place(first)]] if place(first) == place(last)
                    else [[place(first)], [place(last)]],
    }  # fmt: skip


def total_question(n: int, metric: str, values: dict[str, dict[str, Any]], schema: Any) -> dict:
    total = sum(v["value_std"] for v in values.values())
    name = kpi(metric, schema)
    unit = schema.dimensions[schema.metrics[metric].dimension].unit
    companies = list(values)
    return {
        "id": f"s{n:02d}", "type": "total", "origin": "kpi_store",
        "question": f"In their latest reporting years, what were the combined {name} of"
                    f" {names(companies)}?",
        "answer": f"{total:,.0f} {unit} in all: " + "; ".join(
            f"{display_name(c)} {written(values[c])}" for c in companies) + ".",
        "cells": [cell(values[c]) for c in companies],
        "amounts": [[round(total, 1), round(total / 1e6, 2)]],
        "evidence": [[place(values[c])] for c in companies],
    }  # fmt: skip


def unanswerable(n: int, company: str, metric: str, year: int, schema: Any) -> dict:
    return {
        "id": f"u{n:02d}", "type": "unanswerable", "origin": "kpi_store",
        "question": f"What did {display_name(company)} report as its {kpi(metric, schema)}"
                    f" for {year}?",
        "answer": None, "evidence": [],
    }  # fmt: skip


def draft(name: str) -> dict[str, Any]:
    schema = load_schema()
    reports = latest_reports()
    questions: list[dict] = []
    for metric in COMPARE:
        values = latest_values(metric, reports)
        if len(values) >= 3:
            questions.append(compare_question(len(questions) + 1, metric, values, schema))
    trends = [("nvidia", "water_withdrawal"), ("amd", "scope3"), ("micron", "scope1"),
              ("equinix", "scope2_market"), ("amazon", "scope1")]  # fmt: skip
    for i, (company, metric) in enumerate(trends, start=1):
        if company not in reports:
            continue
        if q := trend_question(i, company, metric, reports[company], schema):
            questions.append(q)
    for i, metric in enumerate(TOTALS, start=1):
        values = latest_values(metric, reports)
        if len(values) >= 3:
            questions.append(total_question(i, metric, values, schema))
    latest = {c: int(d.split("_fy")[1][:4]) for c, d in reports.items()}
    for i, (company, metric) in enumerate([("amd", "scope1"), ("micron", "water_withdrawal")], 1):
        if company in reports:
            questions.append(unanswerable(i, company, metric, latest[company] + 2, schema))
    return {"name": name, "scope": list(reports.values()), "status": "draft",
            "questions": questions}  # fmt: skip


HEADER = """# Questions across the five companies' latest reports (esg.eval.corpus --set {name}),
# drafted by code from the KPI store (python -m esg.eval.corpus_draft): compare the companies,
# follow one company across years, add values up, or ask for a future year no report holds.
# Every number comes from the store; code computed the changes, conversions and sums. A jury of
# three model families confirmed each value on its table (two of three), see {name}.jury.md;
# questions with a value not confirmed were dropped. Keys as in fy2025.yaml.
"""


class Check(BaseModel):
    value: str
    verdict: Literal["confirmed", "not_found", "different"]


class Verdicts(BaseModel):
    checks: list[Check]


def table_text(doc_id: str, element_id: str, cache: dict) -> str:
    if doc_id not in cache:
        cache[doc_id] = {e["element_id"]: e for e in viewer.read_clean(doc_id)[0]}
    element = cache[doc_id].get(element_id)
    return element["text"] if element else "(not found)"


def claims(q: dict[str, Any]) -> list[str]:
    """The values a question's answer rests on, as `company, metric, year: value unit`."""
    return [part.strip() for part in q["answer"].split(":", 1)[-1].rstrip(".").split(";")
            if part.strip()]  # fmt: skip


def verify(path: Path) -> tuple[dict, list[str]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    cache: dict = {}
    prompt = (llm.PROMPTS / PROMPT).read_text(encoding="utf-8")
    kept, lines = [], [f"# Jury check of {path.name}, {date.today().isoformat()}", ""]
    for q in data["questions"]:
        if q["type"] == "unanswerable":
            kept.append(q)
            continue
        tables = "\n\n".join(
            f"[{p}]\n{table_text(p.split()[0], p.split()[2], cache)}"
            for group in q["evidence"]
            for p in group
        )
        text = prompt.replace("{{tables}}", tables).replace("{{answer}}", q["answer"])
        votes: dict[str, int] = defaultdict(int)
        lines.append(f"## {q['id']}: {q['question']}")
        for juror in JURY:
            reply = llm.ask(text, Verdicts, jury_config(juror))
            if reply is None:
                lines.append(f"- {short(juror)}: no verdict")
                continue
            confirmed = all(c.verdict == "confirmed" for c in reply.checks) and reply.checks
            votes["yes"] += bool(confirmed)
            detail = ", ".join(f"{c.value}: {c.verdict}" for c in reply.checks)
            lines.append(f"- {short(juror)}: {'confirmed' if confirmed else 'not'} ({detail})")
        keep = votes["yes"] >= 2
        lines.append(f"- **{'kept' if keep else 'dropped'}** ({votes['yes']} of {len(JURY)})\n")
        if keep:
            kept.append(q)
    data["questions"] = kept
    data["status"] = "verified"
    return data, lines


def write(data: dict[str, Any], path: Path) -> None:
    CorpusGold.model_validate(data)  # the eval must be able to read it
    body = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)
    path.write_text(HEADER.format(name=data["name"]) + body, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Draft questions across reports from the KPIs.")
    parser.add_argument("--name", default="esg5", help="the set's file in eval/qa_corpus/")
    parser.add_argument("--verify", action="store_true", help="have the jury check the values")
    args = parser.parse_args(argv)
    path = CORPUS_DIR / f"{args.name}.yaml"
    if args.verify:
        data, lines = verify(path)
        write(data, path)
        (CORPUS_DIR / f"{args.name}.jury.md").write_text("\n".join(lines), encoding="utf-8")
        cost = llm.usage_metrics().get("usage_cost_usd", 0)
        print(f"{path}: {len(data['questions'])} questions kept, jury ${cost:.3f}")
        return 0
    data = draft(args.name)
    write(data, path)
    kinds = defaultdict(int)
    for q in data["questions"]:
        kinds[q["type"]] += 1
    print(f"{path}: {len(data['questions'])} questions {dict(kinds)}, scope {data['scope']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
