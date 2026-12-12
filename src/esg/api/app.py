"""The web UI's backend (Phase 7): a FastAPI app over the pipeline's outputs.

It only wraps functions that exist elsewhere and computes nothing of its own: the reports and
their KPIs, entities and summaries from SQLite (esg.storage.queries), a KPI's yearly series
(metric_series), answers (esg.qa.ask) and PDF pages with their boxes framed (esg.viewer).

    make api   # http://localhost:8000/api/docs

    GET  /api/reports                     every report in the catalogue, with what is processed
    GET  /api/reports/{doc_id}            header, KPIs of its year, summary, targets, standards
    GET  /api/reports/{doc_id}/kpis       every KPI value with its cell
    GET  /api/reports/{doc_id}/entities   every entity with its mentions
    GET  /api/reports/{doc_id}/pages/{n}  the page as PNG, with `box=x0,y0,x1,y1` framed
    GET  /api/metrics?docs=               the KPI schema; with docs, which reports give a value
    GET  /api/compare?metric=&docs=       a KPI per year for each report, in its standard unit
    POST /api/ask                         an answer with its sources (pages, cells, boxes)
"""

from __future__ import annotations

import csv
import io
from functools import cache
from pathlib import Path
from typing import Annotated, Any

import yaml
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from esg import paths, viewer
from esg.extraction.schema import load_schema
from esg.ingestion.manifest import load_manifest
from esg.storage import queries

COVERAGE = {"environment only": ["E"], "E, S and G": ["E", "S", "G"]}
MAX_SCALE = 3.0


def company_names() -> dict[str, str]:
    config = yaml.safe_load(paths.COMPANIES.read_text(encoding="utf-8"))["companies"]
    return {key: c["name"] for key, c in config.items()}


def coverage(company: str) -> list[str]:
    """E, S and G as the company's report series covers them (configs/companies.yaml)."""
    config = yaml.safe_load(paths.COMPANIES.read_text(encoding="utf-8"))["companies"]
    report = config.get(company, {}).get("report", "")
    return next((v for k, v in COVERAGE.items() if k in report), [])


def page_counts(registry: Path = paths.REGISTRY) -> dict[str, int]:
    if not registry.exists():
        return {}
    with registry.open(encoding="utf-8") as f:
        return {r["doc_id"]: int(r["n_pages"]) for r in csv.DictReader(f) if r.get("n_pages")}


class Settings:
    """Where the app reads from; tests point these at temporary files."""

    def __init__(self, db_path: Path = paths.DB, chunk_dir: Path = paths.CHUNKS) -> None:
        self.db_path = db_path
        self.chunk_dir = chunk_dir

    def pdf_of(self, doc_id: str) -> Path | None:
        report = next((r for r in load_manifest() if r.doc_id == doc_id), None)
        return report.pdf_path() if report else None


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=1000)
    doc_ids: list[str] = Field(min_length=1, max_length=25)


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="ESG Intelligence Assistant", docs_url="/api/docs",
                  openapi_url="/api/openapi.json")  # fmt: skip
    app.state.settings = settings or Settings()

    def cfg(request: Request) -> Settings:
        return request.app.state.settings

    def known(request: Request, doc_id: str) -> dict[str, Any]:
        doc = next((d for d in documents(cfg(request)) if d["doc_id"] == doc_id), None)
        if doc is None:
            raise HTTPException(404, f"unknown report {doc_id!r}")
        return doc

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/reports")
    def reports(request: Request) -> list[dict[str, Any]]:
        return documents(cfg(request))

    @app.get("/api/reports/{doc_id}")
    def report(request: Request, doc_id: str) -> dict[str, Any]:
        doc = known(request, doc_id)
        db = cfg(request).db_path
        found = queries.entities(db, doc_id) if doc["entities"] else []
        standards = sorted((e for e in found if e["label"] == "standard"),
                           key=lambda e: (-len(e["mentions"]), e["name"]))  # fmt: skip
        summary = queries.summary(db, doc_id) if doc["has_summary"] else None
        return doc | {
            "kpis_latest": latest_kpis(db, doc_id, doc["fiscal_year"]) if doc["kpis"] else [],
            "summary": summary,
            "standards": [
                {k: e[k] for k in ("id", "name", "context", "pages")}
                | {"mentions": len(e["mentions"])}
                for e in standards
            ],  # fmt: skip
        }

    @app.get("/api/reports/{doc_id}/kpis")
    def kpis(request: Request, doc_id: str) -> list[dict[str, Any]]:
        known(request, doc_id)
        return queries.observations(cfg(request).db_path, doc_id)

    @app.get("/api/reports/{doc_id}/entities")
    def entities(request: Request, doc_id: str) -> list[dict[str, Any]]:
        known(request, doc_id)
        return queries.entities(cfg(request).db_path, doc_id)

    @app.get("/api/reports/{doc_id}/pages/{page}", response_class=Response)
    def page_image(
        request: Request,
        doc_id: str,
        page: int,
        box: Annotated[list[str] | None, Query(description="x0,y0,x1,y1 in PDF points")] = None,
        scale: Annotated[float, Query(gt=0, le=MAX_SCALE)] = 1.6,
    ) -> Response:
        doc = known(request, doc_id)
        pdf = cfg(request).pdf_of(doc_id)
        if pdf is None or not pdf.exists():
            raise HTTPException(404, f"the PDF of {doc_id} is not on disk")
        if not 1 <= page <= (doc["pages"] or viewer.page_count(pdf)):
            raise HTTPException(404, f"{doc_id} has no page {page}")
        try:
            boxes = [viewer.Box([float(v) for v in b.split(",")], "text", selected=True)
                     for b in box or []]  # fmt: skip
        except ValueError as e:
            raise HTTPException(422, "box must be four numbers: x0,y0,x1,y1") from e
        if any(len(b.bbox) != 4 for b in boxes):
            raise HTTPException(422, "box must be four numbers: x0,y0,x1,y1")
        image = viewer.draw_highlights(rendered(str(pdf), page, scale), boxes, scale)
        out = io.BytesIO()
        image.save(out, format="PNG")
        return Response(out.getvalue(), media_type="image/png",
                        headers={"Cache-Control": "max-age=3600"})  # fmt: skip

    @app.get("/api/metrics")
    def metrics(
        request: Request, docs: Annotated[list[str] | None, Query()] = None
    ) -> list[dict[str, Any]]:
        """The KPI schema; with `docs`, each metric also lists the reports that give a value."""
        schema = load_schema()
        db = cfg(request).db_path
        covered = queries.metric_coverage(db, docs) if docs and db.exists() else {}
        return [{"key": key, "name": m.name, "topic": m.topic, "role": m.role,
                 "unit": schema.dimensions[m.dimension].unit}
                | ({"docs_with_values": covered.get(key, [])} if docs else {})
                for key, m in schema.metrics.items()]  # fmt: skip

    @app.get("/api/compare")
    def compare(
        request: Request,
        metric: str,
        docs: Annotated[list[str], Query(min_length=1)],
    ) -> dict[str, Any]:
        schema = load_schema()
        if metric not in schema.metrics:
            raise HTTPException(404, f"unknown metric {metric!r}")
        series = []
        for doc_id in docs:
            doc = known(request, doc_id)
            rows = queries.metric_series(cfg(request).db_path, doc_id, metric)
            series.append({
                "doc_id": doc_id, "company": doc["company"], "company_name": doc["company_name"],
                "fiscal_year": doc["fiscal_year"], "period_start": doc["period_start"],
                "period_end": doc["period_end"], "calendar_year": doc["calendar_year"],
                "values": [{k: r[k] for k in ("value", "unit", "value_std", "unit_std", "page",
                                              "element_id", "bbox", "flags")}
                           | {"year": year, "written": queries.written(r)}
                           for year, r in rows.items()],
            })  # fmt: skip
        m = schema.metrics[metric]
        return {"metric": metric, "name": m.name, "unit": schema.dimensions[m.dimension].unit,
                "series": series}  # fmt: skip

    @app.post("/api/ask")
    def ask(request: Request, body: AskRequest) -> dict[str, Any]:
        for doc_id in body.doc_ids:
            if not known(request, doc_id)["indexed"]:
                raise HTTPException(409, f"{doc_id} is not indexed yet: run the pipeline")
        from esg.qa import ask as qa

        chunks, retriever = index_of(tuple(body.doc_ids), cfg(request).chunk_dir)
        out = qa.answer(body.question, body.doc_ids, chunks, retriever)
        return answer_json(out, {c.chunk_id: c for c in chunks})

    return app


def documents(settings: Settings) -> list[dict[str, Any]]:
    """Every report in the catalogue, newest first, with what the pipeline produced for it."""
    names = company_names()
    pages = page_counts()
    counts = queries.report_counts(settings.db_path) if settings.db_path.exists() else {}
    calendar = {k for k, c in yaml.safe_load(paths.COMPANIES.read_text(encoding="utf-8"))
                ["companies"].items() if c.get("fiscal_year_end") == "December 31"}  # fmt: skip
    out = []
    for r in load_manifest():
        n = counts.get(r.doc_id, {})
        out.append({
            "doc_id": r.doc_id, "company": r.company,
            "company_name": names.get(r.company, r.company.title()),
            "report_title": r.report_title, "fiscal_year": r.coverage_fiscal_year,
            "period_start": r.period_start.isoformat(), "period_end": r.period_end.isoformat(),
            "publication_year": r.publication_year, "calendar_year": r.company in calendar,
            "coverage": coverage(r.company), "pages": pages.get(r.doc_id),
            "kpis": n.get("kpis", 0), "entities": n.get("entities", 0),
            "has_summary": bool(n.get("summary")),
            "indexed": (settings.chunk_dir / f"{r.doc_id}.jsonl").exists(),
        })  # fmt: skip
    return sorted(out, key=lambda d: (-d["fiscal_year"], d["company"]))


def latest_kpis(db_path: Path, doc_id: str, year: int) -> list[dict[str, Any]]:
    """The report's KPIs of its own fiscal year in schema order, each with the year before."""
    schema = load_schema()
    out = []
    for key, m in schema.metrics.items():
        if m.role != "kpi":
            continue
        rows = queries.metric_series(db_path, doc_id, key)
        if year not in rows:
            continue
        now, before = rows[year], rows.get(year - 1)
        change = None
        if before and before["value_std"] not in (None, 0) and now["value_std"] is not None:
            change = (now["value_std"] - before["value_std"]) / abs(before["value_std"]) * 100
        out.append({"metric": key, "name": m.name, "topic": m.topic, "year": year,
                    "value": now["value"], "unit": now["unit"], "written": queries.written(now),
                    "value_std": now["value_std"], "unit_std": now["unit_std"],
                    "page": now["page"], "bbox": now["bbox"],
                    "previous": before["value"] if before else None,
                    "change_pct": change})  # fmt: skip
    return out


@cache
def rendered(pdf: str, page: int, scale: float) -> Any:
    return viewer.render_page(Path(pdf), page, scale)


@cache
def index_of(doc_ids: tuple[str, ...], chunk_dir: Path) -> tuple[list, Any]:
    """The chunks and retriever of some reports, built once per set of reports."""
    from esg.indexing.index import load_chunks, load_retriever

    return load_chunks(list(doc_ids), chunk_dir), load_retriever(list(doc_ids), chunk_dir)


def answer_json(out: Any, chunks: dict[str, Any]) -> dict[str, Any]:
    """An answer of the chain or the graph, with each cited source's report, pages and boxes.
    The graph brings its own sources (chunks and facts); the chain cites chunk ids."""
    from esg.qa.graph import Fact

    sources = getattr(out, "sources", None) or chunks
    cited = []
    for n, source_id in enumerate(out.citations, start=1):
        s = sources.get(source_id)
        if s is None:
            continue
        is_fact = isinstance(s, Fact)
        cited.append({
            "n": n, "id": source_id, "kind": "fact" if is_fact else "passage",
            "doc_id": s.doc_id, "pages": list(s.pages),
            "text": s.text.split("] ", 1)[-1] if is_fact else s.text[:600],
            "boxes": [{"page": p, "bbox": list(b)} for p, b in s.boxes],
        })  # fmt: skip
    return {
        "answer": out.answer, "found": out.found, "value": out.value, "unit": out.unit,
        "system": "graph" if hasattr(out, "route") else "chain",
        "route": getattr(out, "route", None), "verified": getattr(out, "verified", True),
        "unverified": list(getattr(out, "unverified", ())), "seconds": out.seconds,
        "valid": out.valid, "citations": cited,
    }  # fmt: skip


app = create_app()
