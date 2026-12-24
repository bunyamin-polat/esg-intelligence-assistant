"""What every route of the backend shares: where the app reads from (`Settings`), the reports of
the library, and the search index and page images kept between requests."""

from __future__ import annotations

import csv
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request

from esg import paths, viewer
from esg.ingestion.manifest import Report, load_companies, load_reports
from esg.storage import queries

COVERAGE = {"environment only": ["E"], "E, S and G": ["E", "S", "G"]}


def coverage(config: dict[str, Any]) -> list[str]:
    """E, S and G as the company's report series covers them (configs/companies.yaml), or as
    its upload gave them."""
    if config.get("coverage"):
        return list(config["coverage"])
    return next((v for k, v in COVERAGE.items() if k in config.get("report", "")), [])


def page_counts(registry: Path = paths.REGISTRY) -> dict[str, int]:
    if not registry.exists():
        return {}
    with registry.open(encoding="utf-8") as f:
        return {r["doc_id"]: int(r["n_pages"]) for r in csv.DictReader(f) if r.get("n_pages")}


class Settings:
    """Where the app reads from and files uploads; tests point these at temporary files."""

    def __init__(
        self,
        db_path: Path = paths.DB,
        chunk_dir: Path = paths.CHUNKS,
        processed: Path = paths.PROCESSED,
        uploads: Path | None = None,
        raw_root: Path = paths.RAW,
        registry: Path = paths.REGISTRY,
        web_dist: Path | None = None,
        feedback: Path | None = None,
        judged: Path = paths.EVAL / "judged",
        jury: Path | None = None,
    ) -> None:
        self.db_path = db_path
        self.chunk_dir = chunk_dir
        self.processed = processed  # the stages' outputs and their metas
        self.uploads = paths.UPLOADS if uploads is None else uploads  # read when the app starts
        self.raw_root = raw_root
        self.registry = registry
        dist = web_dist or os.environ.get("ESG_WEB_DIST")
        self.web_dist = Path(dist) if dist else None  # the built web app, if the API serves it
        self.feedback = feedback  # where the readers' marks go; None: data/app/feedback.sqlite
        self.judged = judged  # the jury's recorded judgements (eval/judged/)
        self.jury = jury  # answers kept for the jury, its verdicts; None: data/app/jury.sqlite

    def reports(self) -> list[Report]:
        return load_reports(uploads=self.uploads / "manifest.csv")

    def companies(self) -> dict[str, dict[str, Any]]:
        return load_companies(uploads=self.uploads / "companies.yaml")

    def pdf_of(self, doc_id: str) -> Path | None:
        report = next((r for r in self.reports() if r.doc_id == doc_id), None)
        return report.pdf_path(self.raw_root) if report else None

    def has_key(self) -> bool:
        """Whether OPENROUTER_API_KEY is set, in the environment or .env; never its value."""
        from esg.llm import secret

        return bool(secret("OPENROUTER_API_KEY"))

    def stage_names(self, gates: bool = False) -> list[str]:
        from esg.pipeline import stage_names

        return stage_names(gates)

    def run_document(self, doc_id: str, gates: bool, on_stage: Any) -> None:
        from esg.pipeline import run_document

        try:
            run_document(doc_id, on_stage, gates=gates)
        finally:
            index_of.cache_clear()


def cfg(request: Request) -> Settings:
    return request.app.state.settings


def known(request: Request, doc_id: str) -> dict[str, Any]:
    doc = next((d for d in documents(cfg(request)) if d["doc_id"] == doc_id), None)
    if doc is None:
        raise HTTPException(404, f"unknown report {doc_id!r}")
    return doc


def documents(settings: Settings) -> list[dict[str, Any]]:
    """Every report in the catalogue, newest first, with what the pipeline produced for it."""
    companies = settings.companies()
    pages = page_counts(settings.registry)
    counts = queries.report_counts(settings.db_path) if settings.db_path.exists() else {}
    notes = queries.kpi_notes(settings.db_path) if settings.db_path.exists() else {}
    calendar = {k for k, c in companies.items() if c.get("fiscal_year_end") == "December 31"}
    out = []
    for r in settings.reports():
        n = counts.get(r.doc_id, {})
        out.append({
            "doc_id": r.doc_id, "company": r.company, "source": r.source,
            "company_name": companies.get(r.company, {}).get("name", r.company.title()),
            "report_title": r.report_title, "fiscal_year": r.coverage_fiscal_year,
            "period_start": r.period_start.isoformat(), "period_end": r.period_end.isoformat(),
            "publication_year": r.publication_year, "calendar_year": r.company in calendar,
            "coverage": coverage(companies.get(r.company, {})), "pages": pages.get(r.doc_id),
            "kpis": n.get("kpis", 0), "kpi_note": notes.get(r.doc_id),
            "entities": n.get("entities", 0), "has_summary": bool(n.get("summary")),
            "indexed": (settings.chunk_dir / f"{r.doc_id}.jsonl").exists(),
        })  # fmt: skip
    return sorted(out, key=lambda d: (-d["fiscal_year"], d["company"]))


# A rendered page at scale 2 holds about 6 MB, at 4 about 23 MB: the last ones looked at are kept.
@lru_cache(maxsize=24)
def rendered(pdf: str, page: int, scale: float) -> Any:
    return viewer.render_page(Path(pdf), page, scale)


@lru_cache(maxsize=16)
def index_of(doc_ids: tuple[str, ...], chunk_dir: Path) -> tuple[list, Any]:
    """The chunks and retriever of some reports, built once per set of reports; emptied when a
    report is built, so a question never reads an index from before it."""
    from esg.indexing.index import load_chunks, load_retriever

    return load_chunks(list(doc_ids), chunk_dir), load_retriever(list(doc_ids), chunk_dir)
