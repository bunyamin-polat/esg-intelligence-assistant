"""Routes that show the library: its reports, their KPIs, entities, summaries and pages, and one
KPI compared across companies."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from esg import viewer
from esg.api.library import cfg, documents, known, rendered
from esg.extraction.schema import load_schema
from esg.storage import queries

router = APIRouter()
MAX_SCALE = 4.0  # 288 dpi: the page viewer's sharpest zoom on a dense screen


@router.get("/api/reports")
def reports(request: Request) -> list[dict[str, Any]]:
    return documents(cfg(request))


@router.get("/api/reports/{doc_id}")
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
            {k: e[k] for k in ("id", "name", "context", "pages")} | {"mentions": len(e["mentions"])}
            for e in standards
        ],  # fmt: skip
    }


@router.get("/api/reports/{doc_id}/kpis")
def kpis(request: Request, doc_id: str) -> list[dict[str, Any]]:
    known(request, doc_id)
    return queries.observations(cfg(request).db_path, doc_id)


@router.get("/api/reports/{doc_id}/entities")
def entities(request: Request, doc_id: str) -> list[dict[str, Any]]:
    known(request, doc_id)
    return queries.entities(cfg(request).db_path, doc_id)


@router.get("/api/reports/{doc_id}/pages/{page}", response_class=Response)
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


@router.get("/api/metrics")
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


@router.get("/api/compare")
def compare(
    request: Request,
    metric: str,
    docs: Annotated[list[str], Query(min_length=1)],
) -> dict[str, Any]:
    schema = load_schema()
    if metric not in schema.metrics:
        raise HTTPException(404, f"unknown metric {metric!r}")
    info = {doc_id: known(request, doc_id) for doc_id in docs}
    found = queries.company_series(cfg(request).db_path, docs, metric)
    series = []
    for company, rows in found.items():  # one series per company (D95)
        mine = [d for d in docs if info[d]["company"] == company]
        doc = info[max(mine, key=lambda d: (info[d]["fiscal_year"], d))]  # its newest report
        series.append({
            "doc_id": doc["doc_id"], "company": company, "company_name": doc["company_name"],
            "fiscal_year": doc["fiscal_year"], "period_start": doc["period_start"],
            "period_end": doc["period_end"], "calendar_year": doc["calendar_year"],
            "doc_ids": sorted(mine, key=lambda d: info[d]["fiscal_year"], reverse=True),
            "values": [{k: r[k] for k in ("value", "unit", "value_std", "unit_std", "page",
                                          "element_id", "bbox", "warnings", "doc_id")}
                       | {"year": year, "written": queries.written(r),
                          "report_year": info[r["doc_id"]]["fiscal_year"],
                          "restated": [o | {"report_year": info[o["doc_id"]]["fiscal_year"]}
                                       for o in r["restated"]]}
                       for year, r in rows.items()],
        })  # fmt: skip
    m = schema.metrics[metric]
    return {"metric": metric, "name": m.name, "unit": schema.dimensions[m.dimension].unit,
            "series": series}  # fmt: skip


def latest_kpis(db_path: Path, doc_id: str, year: int) -> list[dict[str, Any]]:
    """The report's KPIs of its own fiscal year in schema order, each with the year before and
    the change since then: in % of the value, or in percentage points for a share."""
    schema = load_schema()
    out = []
    for key, m in schema.metrics.items():
        if m.role != "kpi":
            continue
        rows = queries.metric_series(db_path, doc_id, key)
        if year not in rows:
            continue
        now, before = rows[year], rows.get(year - 1)
        change = points = None
        if before and before["value_std"] is not None and now["value_std"] is not None:
            if now["unit_std"] == "%":
                points = now["value_std"] - before["value_std"]
            elif before["value_std"] != 0:
                change = (now["value_std"] - before["value_std"]) / abs(before["value_std"]) * 100
        out.append({"metric": key, "name": m.name, "topic": m.topic, "year": year,
                    "value": now["value"], "unit": now["unit"], "written": queries.written(now),
                    "value_std": now["value_std"], "unit_std": now["unit_std"],
                    "page": now["page"], "bbox": now["bbox"],
                    "previous": before["value"] if before else None,
                    "change_pct": change, "change_pp": points,
                    "warnings": now["warnings"]})  # fmt: skip
    return out
