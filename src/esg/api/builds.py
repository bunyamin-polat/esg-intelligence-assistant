"""Routes that change the library: upload a report, build one, follow the builds, remove one."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from esg.api.jobs import Busy
from esg.api.library import Settings, cfg, documents, index_of, known, rendered
from esg.ingestion import upload

router = APIRouter()
MAX_UPLOAD_BYTES = 150 * 1024 * 1024
NO_KEY = "OPENROUTER_API_KEY is not set: add it to .env"


class UploadDetails(BaseModel):
    company_name: str = Field(min_length=1, max_length=120)
    fiscal_year: int = Field(ge=2000, le=2099)
    period_start: date
    period_end: date
    report_title: str = Field(min_length=1, max_length=300)
    report_type: Literal["environmental", "sustainability", "corporate_responsibility"] = (
        "sustainability"
    )
    coverage: list[Literal["E", "S", "G"]] = Field(min_length=1)


@router.delete("/api/reports/{doc_id}")
def remove_report(request: Request, doc_id: str) -> dict[str, Any]:
    """Take a report out of the library: an upload as a whole, a catalogue report's build
    (esg.ingestion.remove)."""
    from esg.ingestion import remove

    known(request, doc_id)  # 404 for a report the library does not hold
    busy = request.app.state.jobs.busy()
    if busy:
        raise HTTPException(409, f"{busy} is being built or waits to be; try again when done")
    settings = cfg(request)

    def rebuild() -> None:
        from esg.storage.build_db import build

        build(settings.db_path)

    out = remove.remove(
        doc_id, raw_root=settings.raw_root, manifest=settings.uploads / "manifest.csv",
        company_file=settings.uploads / "companies.yaml", registry=settings.registry,
        rebuild=rebuild,
    )  # fmt: skip
    index_of.cache_clear()  # no question reads the index from before
    rendered.cache_clear()
    return {"doc_id": out.doc_id, "whole": out.whole, "files": out.files,
            "vectors": out.vectors}  # fmt: skip


@router.post("/api/uploads")
async def receive_upload(request: Request) -> dict[str, Any]:
    data = await request.body()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "the PDF is larger than 150 MB")
    if not data.startswith(b"%PDF"):
        raise HTTPException(422, "not a PDF file")
    return await run_in_threadpool(inspect_upload, cfg(request), data)


@router.post("/api/uploads/{upload_id}", status_code=202)
def add_upload(request: Request, upload_id: str, body: UploadDetails) -> dict[str, Any]:
    settings = cfg(request)
    need_key(request)
    try:
        pdf = upload.incoming_file(upload_id, settings.uploads / "incoming")
    except ValueError as e:
        raise HTTPException(404, str(e)) from e
    try:
        report = upload.add(
            pdf, upload.Details(**body.model_dump()), settings.raw_root,
            settings.uploads / "manifest.csv", settings.uploads / "companies.yaml",
            settings.registry, settings.reports(),
        )  # fmt: skip
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return start(request, report.doc_id)


@router.post("/api/reports/{doc_id}/process", status_code=202)
def process(request: Request, doc_id: str) -> dict[str, Any]:
    """Put a report in line to be built. A catalogue report whose PDF is not registered yet
    is downloaded from its official URL, registered and checked first; an upload cannot be
    downloaded again."""
    doc = known(request, doc_id)
    need_key(request)
    pdf = cfg(request).pdf_of(doc_id)
    registered = pdf is not None and pdf.is_file() and doc["pages"] is not None
    if not registered and doc["source"] != "official":
        raise HTTPException(409, f"{doc_id} has no PDF on disk: upload it again")
    return start(request, doc_id, gates=not registered)


@router.get("/api/jobs")
def jobs(request: Request) -> list[dict[str, Any]]:
    return [job.json() for job in request.app.state.jobs.all()]


@router.delete("/api/jobs/{doc_id}")
def cancel(request: Request, doc_id: str) -> dict[str, Any]:
    try:
        return request.app.state.jobs.cancel(doc_id).json()
    except Busy as e:
        raise HTTPException(409, str(e)) from e
    except KeyError as e:
        raise HTTPException(404, f"{doc_id} is not waiting to be built") from e


@router.get("/api/jobs/{doc_id}")
def job(request: Request, doc_id: str) -> dict[str, Any]:
    found = request.app.state.jobs.get(doc_id)
    if found is None:
        raise HTTPException(404, f"{doc_id} is not being processed")
    return found.json()


@router.get("/api/estimates")
def estimates(request: Request) -> dict[str, Any] | None:
    from esg import estimates as measured

    found = measured.measure(cfg(request).processed)
    return found.json() if found else None


@router.get("/api/status")
def status(request: Request) -> dict[str, bool]:
    return {"key": cfg(request).has_key()}


def need_key(request: Request) -> None:
    """Refuse a build the models cannot run: it would parse for minutes, then fail."""
    if not cfg(request).has_key():
        raise HTTPException(409, NO_KEY)


def start(request: Request, doc_id: str, gates: bool = False) -> dict[str, Any]:
    """Put a report in line to be built; the same job while it waits or is being built."""
    return request.app.state.jobs.add(doc_id, gates).json()


def inspect_upload(settings: Settings, data: bytes) -> dict[str, Any]:
    """What an uploaded file is: the same report already in the library, or a guess of which
    report it is, for the user to confirm."""
    path = upload.receive(data, settings.uploads / "incoming")
    try:
        seen = upload.inspect(path, settings.registry, settings.reports(), settings.companies())
    except ValueError as e:
        path.unlink(missing_ok=True)
        raise HTTPException(422, str(e)) from e
    duplicate = None
    if seen.duplicate:
        path.unlink(missing_ok=True)
        duplicate = next((d for d in documents(settings) if d["doc_id"] == seen.duplicate), None)
    g = seen.guess
    return {
        "upload_id": seen.upload_id, "pages": seen.pages, "duplicate": duplicate,
        "company": seen.company, "notes": seen.notes,
        "guess": {"company_name": g.company_name, "fiscal_year": g.fiscal_year,
                  "period_start": g.period_start.isoformat(),
                  "period_end": g.period_end.isoformat(), "report_title": g.report_title,
                  "report_type": g.report_type, "coverage": list(g.coverage)},
    }  # fmt: skip
