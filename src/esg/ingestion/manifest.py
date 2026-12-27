"""Report catalogue (data/manifest.csv): schema and parsing.

The manifest holds human-curated facts, one row per report. Facts computed from the PDF
files live in the registry (see register.py).

A report's `use` says what it is for: `library`, shown in the app, or `test`, built like the others
but read by the evaluation sets alone. The column is optional, so an upload is always `library`.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from esg import paths

COLUMNS = (
    "doc_id",
    "company",
    "report_title",
    "report_type",
    "coverage_fiscal_year",
    "period_start",
    "period_end",
    "publication_year",
    "source",
    "source_url",
    "notes",
)
REPORT_TYPES = frozenset({"environmental", "sustainability", "corporate_responsibility"})
SOURCES = frozenset({"official", "responsibilityreports", "upload"})
USES = frozenset({"library", "test"})
DOC_ID = re.compile(r"^(?P<company>[a-z]+)_fy(?P<year>\d{4})_[a-z0-9]+$")


@dataclass(frozen=True)
class Report:
    doc_id: str
    company: str
    report_title: str
    report_type: str
    coverage_fiscal_year: int
    period_start: date
    period_end: date
    publication_year: int
    source: str
    source_url: str
    notes: str = ""
    use: str = "library"

    def pdf_path(self, raw_root: Path | None = None) -> Path:
        """Where the PDF lives: data/raw/<source>/<doc_id>.pdf."""
        return (raw_root or paths.RAW) / self.source / f"{self.doc_id}.pdf"


def read_rows(path: Path = paths.MANIFEST) -> list[dict[str, str]]:
    """Read the manifest as raw strings; raise ValueError if a column is missing."""
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        missing = set(COLUMNS) - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"manifest is missing columns: {sorted(missing)}")
        return list(reader)


def parse_report(row: dict[str, str]) -> Report:
    """Turn one manifest row into a Report; raise ValueError naming the offending field."""
    doc_id = row["doc_id"].strip()
    match = DOC_ID.match(doc_id)
    if not match:
        raise ValueError(f"doc_id {doc_id!r} does not match <company>_fy<year>_<slug>")

    report = Report(
        doc_id=doc_id,
        company=row["company"].strip(),
        report_title=row["report_title"].strip(),
        report_type=row["report_type"].strip(),
        coverage_fiscal_year=_int(row, "coverage_fiscal_year"),
        period_start=_date(row, "period_start"),
        period_end=_date(row, "period_end"),
        publication_year=_int(row, "publication_year"),
        source=row["source"].strip(),
        source_url=row["source_url"].strip(),
        notes=row.get("notes", "").strip(),
        use=(row.get("use") or "library").strip(),
    )

    if match["company"] != report.company:
        raise ValueError(f"doc_id prefix {match['company']!r} != company {report.company!r}")
    if int(match["year"]) != report.coverage_fiscal_year:
        raise ValueError(
            f"doc_id year {match['year']} != coverage_fiscal_year {report.coverage_fiscal_year}"
        )
    if report.report_type not in REPORT_TYPES:
        raise ValueError(f"report_type {report.report_type!r} not in {sorted(REPORT_TYPES)}")
    if report.source not in SOURCES:
        raise ValueError(f"source {report.source!r} not in {sorted(SOURCES)}")
    if report.use not in USES:
        raise ValueError(f"use {report.use!r} not in {sorted(USES)}")
    if report.period_start >= report.period_end:
        raise ValueError(f"period_start {report.period_start} is not before {report.period_end}")
    return report


def load_manifest(path: Path = paths.MANIFEST) -> list[Report]:
    return [parse_report(row) for row in read_rows(path)]


def load_reports(manifest: Path = paths.MANIFEST, uploads: Path | None = None) -> list[Report]:
    """Every report there is: the curated catalogue, then those uploaded through the app. The app
    shows those whose `use` is `library` (esg.api.library.documents)."""
    uploads = paths.UPLOAD_MANIFEST if uploads is None else uploads
    return load_manifest(manifest) + (load_manifest(uploads) if uploads.is_file() else [])


def load_companies(
    config: Path = paths.COMPANIES, uploads: Path | None = None
) -> dict[str, dict[str, Any]]:
    """The companies of configs/companies.yaml, then those first seen in an upload."""
    uploads = paths.UPLOAD_COMPANIES if uploads is None else uploads
    companies = dict(yaml.safe_load(config.read_text(encoding="utf-8"))["companies"])
    if uploads.is_file():
        added = yaml.safe_load(uploads.read_text(encoding="utf-8")) or {}
        for key, company in (added.get("companies") or {}).items():
            companies.setdefault(key, company)
    return companies


def display_name(company: str) -> str:
    """A company's name in answers and charts: its catalogue name without an alias in
    parentheses ("Alphabet (Google)" -> "Alphabet"), else its key in title case."""
    name = load_companies().get(company, {}).get("name") or company.title()
    return name.split(" (")[0]


def _int(row: dict[str, str], field: str) -> int:
    try:
        return int(row[field])
    except ValueError as e:
        raise ValueError(f"{field} {row[field]!r} is not a year") from e


def _date(row: dict[str, str], field: str) -> date:
    try:
        return date.fromisoformat(row[field])
    except ValueError as e:
        raise ValueError(f"{field} {row[field]!r} is not an ISO date (YYYY-MM-DD)") from e
