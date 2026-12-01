"""Read the SQLite database that `build_db` writes. The app takes its numbers from here."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from esg import paths

# What each check flag (esg.extraction.checks) means, for people.
FLAG_TEXT = {
    "unit_unknown": "No known unit, so the value cannot be compared",
    "out_of_range": "Outside the possible range",
    "total_mismatch": "Scope 1 + Scope 2 does not match the reported total",
    "categories_exceed_total": "The Scope 3 categories add up to more than Scope 3",
    "large_change": "More than a threefold change from the year before",
    "conflicting_values": "Another table of the report gives a different value",
}


def connect(db_path: Path = paths.DB) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)  # the app only reads
    con.row_factory = sqlite3.Row
    return con


def reports_with_kpis(db_path: Path = paths.DB) -> list[dict[str, Any]]:
    """Reports that have at least one KPI, with their company and period, newest first. Check
    values (role `check`) do not count as KPIs."""
    with connect(db_path) as con:
        rows = con.execute(
            """SELECT d.*, COUNT(o.id) AS n_kpis
            FROM documents d JOIN metric_observations o USING (doc_id)
            WHERE o.role = 'kpi'
            GROUP BY d.doc_id ORDER BY d.coverage_fiscal_year DESC, d.company"""
        ).fetchall()
    return [dict(r) for r in rows]


def observations(db_path: Path, doc_id: str) -> list[dict[str, Any]]:
    """A report's KPIs in table order (page, row, column), JSON fields decoded."""
    with connect(db_path) as con:
        rows = con.execute(
            "SELECT * FROM metric_observations WHERE doc_id = ? ORDER BY page, row, col",
            (doc_id,),
        ).fetchall()
    out = []
    for row in rows:
        record = dict(row)
        for name in ("bbox", "flags", "combined_with"):
            record[name] = json.loads(record[name]) if record[name] else None
        out.append(record)
    return out
