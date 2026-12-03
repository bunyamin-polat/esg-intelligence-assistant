"""Stage `build_db`: load the stage outputs into SQLite -> data/db/esg.db.

Only this stage writes the database; the app reads numbers from it, never from an LLM. The
database is rebuilt from scratch on every run, into a temporary file that replaces the old one,
so a reader never sees half a database. Tables:

- `documents`: one row per report in data/manifest.csv
- `metric_observations`: every KPI in data/processed/kpi/*.jsonl, with the metric's name, topic
  and role from the schema, its source (page, table, row, column, cell box) and its flags. Role
  `check` marks a value kept only to validate others, such as the Scope 1 and 2 total
- `entities`: every entity in data/processed/entities/*.jsonl, with its definition and source
- `entity_mentions`: where each entity occurs (element and character span), for highlighting
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from esg import paths
from esg.extraction.schema import load_schema
from esg.ingestion.manifest import load_manifest

SCHEMA_SQL = """
CREATE TABLE documents (
    doc_id TEXT PRIMARY KEY,
    company TEXT NOT NULL,
    report_title TEXT NOT NULL,
    coverage_fiscal_year INTEGER NOT NULL,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    publication_year INTEGER NOT NULL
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
    method TEXT NOT NULL,
    verified INTEGER NOT NULL DEFAULT 0  -- checked by hand against the PDF
);
CREATE INDEX observations_by_doc ON metric_observations (doc_id, page);
CREATE INDEX observations_by_metric ON metric_observations (metric, fiscal_year);
CREATE TABLE entities (
    id INTEGER PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES documents (doc_id),
    label TEXT NOT NULL,
    name TEXT NOT NULL,
    aliases TEXT NOT NULL,  -- JSON list, such as an abbreviation
    description TEXT NOT NULL,  -- one sentence; empty when no source says what it is
    source TEXT NOT NULL,  -- wikipedia (first sentence, verbatim) · report · none
    url TEXT,  -- the Wikipedia article
    description_page INTEGER,  -- for source report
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
"""


ENTITIES = paths.PROCESSED / "entities"


def read_records(kpi_dir: Path) -> list[dict[str, Any]]:
    records = []
    for path in sorted(kpi_dir.glob("*.jsonl")):
        with path.open(encoding="utf-8") as f:
            records.extend(json.loads(line) for line in f if line.strip())
    return records


def build(
    db_path: Path = paths.DB, kpi_dir: Path = paths.KPI, entities_dir: Path = ENTITIES
) -> dict[str, int]:
    """Write a fresh database and return the row count per table."""
    schema = load_schema()
    reports = load_manifest()
    records = read_records(kpi_dir)
    entities = read_records(entities_dir)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = db_path.with_name(db_path.name + ".part")
    tmp.unlink(missing_ok=True)
    try:
        with sqlite3.connect(tmp) as con:
            con.executescript(SCHEMA_SQL)
            con.executemany(
                "INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        r.doc_id,
                        r.company,
                        r.report_title,
                        r.coverage_fiscal_year,
                        r.period_start.isoformat(),
                        r.period_end.isoformat(),
                        r.publication_year,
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
        con.close()
        tmp.replace(db_path)
    finally:
        tmp.unlink(missing_ok=True)
    return {
        "documents": len(reports),
        "metric_observations": len(records),
        "entities": len(entities),
    }


def insert_entities(con: sqlite3.Connection, entities: list[dict[str, Any]]) -> None:
    for e in entities:
        cursor = con.execute(
            """INSERT INTO entities (doc_id, label, name, aliases, description, source, url,
            description_page, pages, n_mentions) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                e["doc_id"],
                e["label"],
                e["name"],
                json.dumps(e["aliases"]),
                e["description"],
                e["source"],
                e["url"] or None,
                e["description_page"],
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
