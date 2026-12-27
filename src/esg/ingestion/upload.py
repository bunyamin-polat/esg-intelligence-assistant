"""A PDF uploaded through the app becomes a report of the library.

`inspect` reads the file: is the same report already in the library (sha256, then the text
fingerprint), and which report is it likely to be (company, year, period, title from its cover).
The user confirms or corrects that guess; `add` then files the PDF under data/raw/upload/, adds
its catalogue row to data/uploads/manifest.csv, a company seen for the first time to
data/uploads/companies.yaml, and its registry row. The build stages then run for it as for any
report (`esg.pipeline.run_document`).
"""

from __future__ import annotations

import csv
import os
import re
import shutil
import threading
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from pypdf import PdfReader

from esg import paths
from esg.ingestion.manifest import (
    COLUMNS,
    REPORT_TYPES,
    Report,
    load_companies,
    load_reports,
    parse_report,
)
from esg.ingestion.register import add_to_registry, read_registry, register_pdf, sha256_file

INCOMING = paths.UPLOADS / "incoming"
STALE_S = 24 * 3600  # a waiting upload older than a day was never confirmed
YEARS = range(2000, 2100)
# Words common in English and rare elsewhere: 20-27 % of the words on the first pages of the 25
# reports, 0-3 % in German, French and Spanish text. The app reads English reports (D117).
ENGLISH = frozenset({
    "the", "and", "of", "to", "for", "is", "that", "with", "are", "this",
    "our", "we", "from", "have", "which", "was", "were", "by", "its",
})  # fmt: skip
LANGUAGE_PAGES = 8
MIN_WORDS = 200  # fewer words (a scanned or all-table start) say nothing about the language
MIN_ENGLISH = 0.08
# Left out of a new company's key: "Acme AG" -> acme.
LEGAL_FORMS = {"ag", "sa", "se", "nv", "plc", "inc", "corp", "corporation", "co", "ltd", "llc",
               "gmbh", "group", "holding", "holdings", "company"}  # fmt: skip
_FY = re.compile(r"\bFY\s?'?(\d{4}|\d{2})\b", re.IGNORECASE)
_YEAR = re.compile(r"\b(20\d{2})\b")


@dataclass(frozen=True)
class Details:
    """What the user confirms about an upload."""

    company_name: str
    fiscal_year: int
    period_start: date
    period_end: date
    report_title: str
    report_type: str = "sustainability"
    coverage: tuple[str, ...] = ("E", "S", "G")


@dataclass(frozen=True)
class Inspection:
    upload_id: str  # the file's sha256: where the incoming file waits
    pages: int
    duplicate: str | None  # the doc_id of the same report in the library
    guess: Details
    company: str | None = None  # the guessed company's key, when it is a known one
    notes: list[str] = field(default_factory=list)


def drop_stale(incoming: Path = INCOMING, max_age_s: float = STALE_S) -> None:
    """Delete waiting files older than `max_age_s`: uploads nobody confirmed (the form was
    cancelled or closed) and parts of uploads that broke off."""
    now = time.time()
    for path in [*incoming.glob("*.pdf"), *incoming.glob("*.part")]:
        if now - path.stat().st_mtime > max_age_s:
            path.unlink(missing_ok=True)


def receive(data: bytes, incoming: Path = INCOMING) -> Path:
    """Keep an uploaded file under its sha256 until the user confirms what it is."""
    incoming.mkdir(parents=True, exist_ok=True)
    drop_stale(incoming)
    tmp = incoming / f"receiving-{os.getpid()}-{threading.get_ident()}.part"
    tmp.write_bytes(data)
    path = incoming / f"{sha256_file(tmp)}.pdf"
    tmp.replace(path)
    return path


def incoming_file(upload_id: str, incoming: Path = INCOMING) -> Path:
    """The waiting file of an upload; raises ValueError for an id that is not a sha256 or
    names no waiting file."""
    if not re.fullmatch(r"[0-9a-f]{64}", upload_id):
        raise ValueError("not an upload id")
    path = incoming / f"{upload_id}.pdf"
    if not path.is_file():
        raise ValueError("no such upload: upload the PDF again")
    return path


def find_duplicate(row: dict[str, Any], registry: list[dict[str, str]]) -> str | None:
    """The registered report with the same bytes, else with the same text on its first pages."""
    for key in ("sha256", "text_fingerprint"):
        if not row[key]:
            continue
        match = next((r["doc_id"] for r in registry if r[key] == row[key]), None)
        if match:
            return match
    return None


def known_company(text: str, companies: dict[str, dict[str, Any]]) -> str | None:
    """The key of the first company whose name, key or alias the text contains as a word."""
    for key, company in companies.items():
        names = [key, *company.get("aliases", []), *re.split(r"[()]", company["name"])]
        for name in (n.strip() for n in names):
            if len(name) > 2 and re.search(rf"\b{re.escape(name)}\b", text, re.IGNORECASE):
                return key
    return None


def year_in(text: str) -> int | None:
    """ "FY25" or "FY2025" first, else the latest year the text names."""
    if m := _FY.search(text):
        year = int(m[1])
        return year + 2000 if year < 100 else year
    years = [int(y) for y in _YEAR.findall(text) if int(y) in YEARS]
    return max(years) if years else None


def covered_year(text: str, company: str | None, reports: list[Report], published: date) -> int:
    """The year a report covers: of the years its cover names ("FY25" first, then the latest),
    the first whose period ended before the report came out. A report cannot cover a year still
    running, so a title year that is the publication year ("Google 2026 Environmental Report",
    out in June 2026) or a goal year ("our goals for 2030") is not it. Without one, the last
    period that ended before publication."""
    named = sorted({int(y) for y in _YEAR.findall(text) if int(y) in YEARS}, reverse=True)
    first = year_in(text)
    for year in ([first] if first else []) + named:
        if period_of(company, year, reports)[1] <= published:
            return year
    year = published.year
    while period_of(company, year, reports)[1] > published:
        year -= 1
    return year


def published_on(row: dict[str, Any]) -> date:
    """When a PDF came out: its creation date, if it has one that is not in the future."""
    try:
        created = date.fromisoformat(str(row.get("pdf_created") or ""))
    except ValueError:
        return date.today()
    return min(created, date.today())


def period_of(company: str | None, year: int, reports: list[Report]) -> tuple[date, date]:
    """A known company's period for `year`, shifted from one of its catalogued reports; else
    the calendar year."""
    known = next((r for r in reports if r.company == company), None)
    if known is None:
        return date(year, 1, 1), date(year, 12, 31)
    shift = year - known.coverage_fiscal_year
    return _years_later(known.period_start, shift), _years_later(known.period_end, shift)


def english_share(text: str) -> float | None:
    """The share of common English words in a text, or None when it is too short to tell."""
    words = re.findall(r"[a-zà-ÿß]+", text.lower())
    if len(words) < MIN_WORDS:
        return None
    return round(sum(w in ENGLISH for w in words) / len(words), 2)


def first_pages_text(path: Path, n: int = LANGUAGE_PAGES) -> str:
    """The text of the first pages; a page whose text cannot be read counts as empty."""
    texts = []
    for page in PdfReader(path).pages[:n]:
        try:
            texts.append(page.extract_text() or "")
        except Exception:
            texts.append("")
    return " ".join(texts)


def inspect(
    path: Path,
    registry: Path = paths.REGISTRY,
    reports: list[Report] | None = None,
    companies: dict[str, dict[str, Any]] | None = None,
) -> Inspection:
    """What the file is; raises ValueError for a file that is not a readable PDF."""
    row = register_pdf(path, source="upload")
    reports = load_reports() if reports is None else reports
    companies = load_companies() if companies is None else companies
    title = _pdf_title(path)
    text = f"{title} {row['cover_text']}"
    company = known_company(text, companies)
    year = covered_year(text, company, reports, published_on(row))
    start, end = period_of(company, year, reports)
    words = str(row["cover_text"]).split()
    guess = Details(
        company_name=companies[company]["name"] if company else "",
        fiscal_year=year,
        period_start=start,
        period_end=end,
        report_title=title if len(title) > 5 else " ".join(words[:8]),
        report_type="environmental" if re.search(r"environment", text, re.I) else "sustainability",
        coverage=tuple(_coverage(companies[company])) if company else ("E", "S", "G"),
    )
    # a report kept for the evaluation sets is not in the library: uploading it adds it
    hidden = {r.doc_id for r in reports if r.use == "test"}
    registered = [r for r in read_registry(registry) if r["doc_id"] not in hidden]
    notes = [] if row["text_fingerprint"] else ["No text on the first pages: a scanned PDF?"]
    share = english_share(first_pages_text(path))
    if share is not None and share < MIN_ENGLISH:
        notes.append(
            f"The first pages do not read as English ({share:.0%} common English words, about"
            " 20-27% in an English report). The app reads English reports: its answers,"
            " entities and KPIs may be missing or wrong."
        )
    return Inspection(
        upload_id=str(row["sha256"]),
        pages=int(row["n_pages"]),
        duplicate=find_duplicate(row, registered),
        guess=guess,
        company=company,
        notes=notes,
    )


def company_key(name: str, companies: dict[str, dict[str, Any]]) -> str:
    """A known company's key when the name is one of its names; else the name's letters
    without its legal form."""
    known = known_company(name, companies)
    if known and name.strip().lower() in _names(known, companies[known]):
        return known
    words = [w for w in re.findall(r"[a-z]+", name.lower()) if w not in LEGAL_FORMS]
    key = "".join(words) or re.sub(r"[^a-z]", "", name.lower())
    if not key:
        raise ValueError(f"company name {name!r} has no letters")
    return key


def add(
    pdf: Path,
    details: Details,
    raw_root: Path = paths.RAW,
    manifest: Path = paths.UPLOAD_MANIFEST,
    company_file: Path = paths.UPLOAD_COMPANIES,
    registry: Path = paths.REGISTRY,
    reports: list[Report] | None = None,
) -> Report:
    """File an inspected PDF as a report of the library and return its catalogue entry.

    Raises ValueError for details that do not make a valid catalogue row."""
    reports = load_reports() if reports is None else reports
    companies = load_companies(uploads=company_file)
    if details.report_type not in REPORT_TYPES:
        raise ValueError(f"report_type {details.report_type!r} not in {sorted(REPORT_TYPES)}")
    coverage = [c for c in "ESG" if c in details.coverage]
    if not coverage:
        raise ValueError("coverage needs at least one of E, S and G")
    key = company_key(details.company_name, companies)
    doc_id = _free_doc_id(f"{key}_fy{details.fiscal_year}_upload", {r.doc_id for r in reports})
    end = details.period_end
    report = parse_report({
        "doc_id": doc_id, "company": key, "report_title": details.report_title.strip(),
        "report_type": details.report_type, "coverage_fiscal_year": str(details.fiscal_year),
        "period_start": details.period_start.isoformat(), "period_end": end.isoformat(),
        "publication_year": str(end.year + 1 if end.month >= 6 else end.year),
        "source": "upload", "source_url": "", "notes": "uploaded through the app",
    })  # fmt: skip
    if not report.report_title:
        raise ValueError("the report needs a title")

    target = report.pdf_path(raw_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(pdf, target)
    if key not in companies:
        _add_company(company_file, key, details, coverage)
    _append_row(manifest, report)
    add_to_registry(register_pdf(target, source="upload"), registry)
    return report


def _names(key: str, company: dict[str, Any]) -> set[str]:
    names = [key, *company.get("aliases", []), company["name"], *re.split(r"[()]", company["name"])]
    return {n.strip().lower() for n in names if n.strip()}


def _coverage(company: dict[str, Any]) -> list[str]:
    if company.get("coverage"):
        return list(company["coverage"])
    return ["E"] if "environment only" in company.get("report", "") else ["E", "S", "G"]


def _free_doc_id(doc_id: str, taken: set[str]) -> str:
    n = 2
    candidate = doc_id
    while candidate in taken:
        candidate, n = f"{doc_id}{n}", n + 1
    return candidate


def _add_company(path: Path, key: str, details: Details, coverage: list[str]) -> None:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else None
    data = data or {"companies": {}}
    end = details.period_end
    data["companies"][key] = {
        "name": details.company_name.strip(),
        "fiscal_year_end": f"{end:%B} {end.day}",
        "report": details.report_title.strip(),
        "coverage": coverage,
        "aliases": [],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def _append_row(path: Path, report: Report) -> None:
    new = not path.is_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = COLUMNS if new else path.read_text(encoding="utf-8").splitlines()[0].split(",")
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        if new:
            writer.writeheader()
        writer.writerow({
            "doc_id": report.doc_id, "company": report.company,
            "report_title": report.report_title, "report_type": report.report_type,
            "coverage_fiscal_year": report.coverage_fiscal_year,
            "period_start": report.period_start.isoformat(),
            "period_end": report.period_end.isoformat(),
            "publication_year": report.publication_year, "source": report.source,
            "source_url": report.source_url, "notes": report.notes,
        })  # fmt: skip


def _pdf_title(path: Path) -> str:
    try:
        title = (PdfReader(path).metadata or {}).get("/Title") or ""
    except Exception:
        return ""
    title = " ".join(str(title).split())
    return "" if title.lower().endswith((".pdf", ".indd", ".docx")) else title


def _years_later(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:  # 29 February
        return day.replace(year=day.year + years, day=28)
