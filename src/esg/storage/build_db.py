"""Stage `build_db`: load the stage outputs into SQLite -> data/db/esg.db.

Only this stage writes the database; the app reads numbers from it, never from an LLM. The
database is rebuilt from scratch on every run, into a temporary file that replaces the old one,
so a reader never sees half a database. Tables:

- `documents`: one row per report in data/manifest.csv, with the kpi stage's note on why a report
  has no KPIs, such as numbers written with a decimal comma
- `metric_observations`: every KPI in data/processed/kpi/*.jsonl, with the metric's name, topic
  and role from the schema, its source (page, table, row, column, cell box) and its flags. Role
  `check` marks a value kept only to validate others, such as the Scope 1 and 2 total
- `entities`: every entity in data/processed/entities/*.jsonl, with its pages
- `entity_mentions`: where each entity occurs (element and character span), for highlighting
- `summaries`: the method and model of each report's summary in data/processed/summaries
- `summary_bullets`: the summary's bullets per topic (current state or targets), with their
  pages and the numbers not found on those pages
- `targets`: the targets the summary lists (goal, level, base and target year, status, pages); one
  whose deadline is after the report's year is never "not met" (`target_status`)
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

from esg import paths
from esg.extraction.schema import load_schema
from esg.ingestion.manifest import load_reports

SCHEMA_SQL = """
CREATE TABLE documents (
    doc_id TEXT PRIMARY KEY,
    company TEXT NOT NULL,
    report_title TEXT NOT NULL,
    coverage_fiscal_year INTEGER NOT NULL,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    publication_year INTEGER NOT NULL,
    kpi_note TEXT  -- why the kpi stage read no values (its meta's note), or NULL
);
CREATE TABLE metric_observations (
    id INTEGER PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES documents (doc_id),
    metric TEXT NOT NULL,
    metric_name TEXT NOT NULL,
    topic TEXT NOT NULL,
    role TEXT NOT NULL,  -- kpi (shown and compared) or check (only validates others)
    fiscal_year INTEGER NOT NULL,
    value REAL NOT NULL,
    unit TEXT,
    value_std REAL,
    unit_std TEXT NOT NULL,
    boundary TEXT NOT NULL,
    combined_with TEXT NOT NULL,  -- JSON list
    page INTEGER NOT NULL,
    element_id TEXT NOT NULL,
    row INTEGER NOT NULL,
    col INTEGER NOT NULL,
    bbox TEXT,  -- JSON [left, top, right, bottom], PDF points, top-left origin
    cell_text TEXT NOT NULL,
    label TEXT NOT NULL,
    footnote TEXT,
    qualifier TEXT,
    flags TEXT NOT NULL,  -- JSON list
    method TEXT NOT NULL
);
CREATE INDEX observations_by_doc ON metric_observations (doc_id, page);
CREATE INDEX observations_by_metric ON metric_observations (metric, fiscal_year);
CREATE TABLE entities (
    id INTEGER PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES documents (doc_id),
    label TEXT NOT NULL,
    name TEXT NOT NULL,
    aliases TEXT NOT NULL,  -- JSON list, such as an abbreviation
    context TEXT NOT NULL,  -- what the report says about it, a few words written by the model
    pages TEXT NOT NULL,  -- JSON list
    n_mentions INTEGER NOT NULL
);
CREATE TABLE entity_mentions (
    entity_id INTEGER NOT NULL REFERENCES entities (id),
    page INTEGER NOT NULL,
    element_id TEXT NOT NULL,
    start INTEGER NOT NULL,  -- character offsets in the clean element text
    "end" INTEGER NOT NULL,
    text TEXT NOT NULL
);
CREATE INDEX entities_by_doc ON entities (doc_id, label);
CREATE INDEX mentions_by_entity ON entity_mentions (entity_id);
CREATE TABLE summaries (
    doc_id TEXT PRIMARY KEY REFERENCES documents (doc_id),
    method TEXT NOT NULL,  -- map_reduce or whole (E11)
    model TEXT NOT NULL
);
CREATE TABLE summary_bullets (
    id INTEGER PRIMARY KEY,  -- in template order: topic, then state before targets
    doc_id TEXT NOT NULL REFERENCES summaries (doc_id),
    topic TEXT NOT NULL,
    topic_title TEXT NOT NULL,
    kind TEXT NOT NULL,  -- state or target
    text TEXT NOT NULL,  -- written by the model
    pages TEXT NOT NULL,  -- JSON list
    unverified TEXT NOT NULL  -- JSON list: numbers no cited page writes
);
CREATE TABLE targets (
    id INTEGER PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES summaries (doc_id),
    topic TEXT NOT NULL,
    goal TEXT NOT NULL,
    target_value TEXT NOT NULL,  -- as written: 50%, net zero
    base_year TEXT NOT NULL,  -- as written: FY23, 2019; empty when none
    target_year TEXT NOT NULL,
    status TEXT NOT NULL,  -- achieved, on_track, not_met, new or not_stated
    progress TEXT NOT NULL,
    pages TEXT NOT NULL,  -- JSON list
    unverified TEXT NOT NULL  -- JSON list
);
CREATE INDEX bullets_by_doc ON summary_bullets (doc_id);
CREATE INDEX targets_by_doc ON targets (doc_id);
"""


ENTITIES = paths.PROCESSED / "entities"
SUMMARIES = paths.PROCESSED / "summaries"


def read_records(kpi_dir: Path) -> list[dict[str, Any]]:
    records = []
    for path in sorted(kpi_dir.glob("*.jsonl")):
        with path.open(encoding="utf-8") as f:
            records.extend(json.loads(line) for line in f if line.strip())
    return records


def read_notes(kpi_dir: Path) -> dict[str, str]:
    """The kpi stage's note per report, where its meta has one."""
    notes = {}
    for path in sorted(kpi_dir.glob("*.meta.json")):
        note = json.loads(path.read_text(encoding="utf-8")).get("note")
        if note:
            notes[path.name.removesuffix(".meta.json")] = note
    return notes


def read_summaries(summaries_dir: Path) -> list[dict[str, Any]]:
    """Each report's summary with its method and model (from its meta file)."""
    out = []
    for path in sorted(summaries_dir.glob("*.meta.json")):
        meta = json.loads(path.read_text(encoding="utf-8"))
        summary_path = path.with_name(path.name.removesuffix(".meta.json") + ".json")
        if summary_path.exists():
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            out.append(summary | {"method": meta["method"], "model": meta["model"]})
    return out


def build(
    db_path: Path = paths.DB,
    kpi_dir: Path = paths.KPI,
    entities_dir: Path = ENTITIES,
    summaries_dir: Path = SUMMARIES,
) -> dict[str, int]:
    """Write a fresh database and return the row count per table."""
    schema = load_schema()
    reports = load_reports()
    records = read_records(kpi_dir)
    notes = read_notes(kpi_dir)
    stale = [r for r in records if r["metric"] not in schema.metrics]
    if stale:  # written before the schema dropped the metric (D102); the kpi stage redoes them
        docs = sorted({r["doc_id"] for r in stale})
        print(f"skipped {len(stale)} values of metrics the schema no longer has, from {docs}:"
              " run the kpi stage again", file=sys.stderr)  # fmt: skip
        records = [r for r in records if r["metric"] in schema.metrics]
    entities = read_records(entities_dir)
    summaries = read_summaries(summaries_dir)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = db_path.with_name(db_path.name + ".part")
    tmp.unlink(missing_ok=True)
    try:
        with sqlite3.connect(tmp) as con:
            con.executescript(SCHEMA_SQL)
            con.executemany(
                "INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        r.doc_id,
                        r.company,
                        r.report_title,
                        r.coverage_fiscal_year,
                        r.period_start.isoformat(),
                        r.period_end.isoformat(),
                        r.publication_year,
                        notes.get(r.doc_id),
                    )
                    for r in reports
                ],
            )
            con.executemany(
                """INSERT INTO metric_observations (doc_id, metric, metric_name, topic, role,
                fiscal_year, value, unit, value_std, unit_std, boundary, combined_with, page,
                element_id, row, col, bbox, cell_text, label, footnote, qualifier, flags, method)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [row(record, schema) for record in records],
            )
            insert_entities(con, entities)
            insert_summaries(con, summaries, {r.doc_id: r.coverage_fiscal_year for r in reports})
        con.close()
        tmp.replace(db_path)
    finally:
        tmp.unlink(missing_ok=True)
    return {
        "documents": len(reports),
        "metric_observations": len(records),
        "entities": len(entities),
        "summaries": len(summaries),
    }


def insert_entities(con: sqlite3.Connection, entities: list[dict[str, Any]]) -> None:
    for e in entities:
        cursor = con.execute(
            """INSERT INTO entities (doc_id, label, name, aliases, context, pages, n_mentions)
            VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                e["doc_id"],
                e["label"],
                e["name"],
                json.dumps(e["aliases"]),
                e.get("context", ""),
                json.dumps(e["pages"]),
                len(e["mentions"]),
            ),
        )
        con.executemany(
            'INSERT INTO entity_mentions (entity_id, page, element_id, start, "end", text)'
            " VALUES (?, ?, ?, ?, ?, ?)",
            [
                (cursor.lastrowid, m["page"], m["element_id"], m["start"], m["end"], m["text"])
                for m in e["mentions"]
            ],
        )


# The year of a deadline as reports write it: "2030", "FY30", "CY2030"
DEADLINE = re.compile(r"\b(?:(20\d{2})|[FC]Y\s?'?(?:20)?(\d{2}))\b", re.IGNORECASE)


def target_status(target: dict[str, Any], report_year: int | None) -> str:
    """A target's status as summarized, but none is "not met" before its deadline: the model wrote
    it for goals of 2030 that a 2025 report is still short of. Such a status is not stated; the
    progress the report gives says how far it is."""
    found = DEADLINE.search(target["target_year"])
    year = int(found[1] or f"20{found[2]}") if found else None
    early = year is not None and report_year is not None and year > report_year
    return "not_stated" if target["status"] == "not_met" and early else target["status"]


def insert_summaries(
    con: sqlite3.Connection, summaries: list[dict[str, Any]], years: dict[str, int]
) -> None:
    """The summaries, their bullets and targets; `years` gives each report's fiscal year."""
    for s in summaries:
        values = (s["doc_id"], s["method"], s["model"])
        con.execute("INSERT INTO summaries VALUES (?, ?, ?)", values)
        con.executemany(
            """INSERT INTO summary_bullets (doc_id, topic, topic_title, kind, text, pages,
            unverified) VALUES (?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    s["doc_id"],
                    t["topic"],
                    t["title"],
                    kind,
                    b["text"],
                    json.dumps(b["pages"]),
                    json.dumps(b["unverified"]),
                )
                for t in s["topics"]
                for kind, key in (("state", "state"), ("target", "targets"))
                for b in t[key]
            ],  # fmt: skip
        )
        con.executemany(
            """INSERT INTO targets (doc_id, topic, goal, target_value, base_year, target_year,
            status, progress, pages, unverified) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    s["doc_id"],
                    t["topic"],
                    t["goal"],
                    t["target_value"],
                    t["base_year"],
                    t["target_year"],
                    target_status(t, years.get(s["doc_id"])),
                    t["progress"],
                    json.dumps(t["pages"]),
                    json.dumps(t["unverified"]),
                )
                for t in s["targets"]
            ],  # fmt: skip
        )


def row(record: dict[str, Any], schema) -> tuple:
    metric = schema.metrics[record["metric"]]
    return (
        record["doc_id"],
        record["metric"],
        metric.name,
        metric.topic,
        metric.role,
        record["fiscal_year"],
        record["value"],
        record["unit"],
        record["value_std"],
        schema.dimensions[metric.dimension].unit,
        record["boundary"],
        json.dumps(record["combined_with"]),
        record["page"],
        record["element_id"],
        record["row"],
        record["col"],
        json.dumps(record["bbox"]) if record["bbox"] else None,
        record["cell_text"],
        record["label"],
        record["footnote"],
        record["qualifier"],
        json.dumps(record["flags"]),
        record["method"],
    )


def main(db_path: Path = paths.DB, kpi_dir: Path = paths.KPI) -> int:
    counts = build(db_path, kpi_dir)
    print(f"{db_path}: " + ", ".join(f"{n} {table}" for table, n in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
