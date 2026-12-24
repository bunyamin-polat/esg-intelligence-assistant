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
    GET  /api/compare?metric=&docs=       a KPI per year for each company, in its standard unit
    POST /api/ask                         an answer with its sources (pages, cells, boxes);
                                          each question is understood first (`history`:
                                          the conversation, for a follow-up)
    POST /api/ask/stream                  the same, each step sent as it ends (server-sent
                                          events), then the answer
    GET  /api/conversations/{id}          the turns the server keeps for a conversation
    POST /api/feedback                    a reader's mark on an answer: right or wrong, with a
                                          note (esg.qa.feedback)
    POST /api/answers/{id}/jury           ask a jury of three model families whether an answer
                                          holds, claim by claim (esg.qa.jury); asked again,
                                          the verdict it gave, at no cost
    DELETE /api/reports/{doc_id}          take a report out: an upload as a whole, a catalogue
                                          report's build (it can be processed again)
    POST /api/uploads                     a PDF (body): is it in the library, which report is it
    POST /api/uploads/{id}                the confirmed details: add the report and build it
    POST /api/reports/{doc_id}/process    put a catalogue report in line to be built; one not
                                          on disk yet is downloaded from its official URL first
    GET  /api/jobs                        the builds: running, waiting in line, ended
    GET  /api/jobs/{doc_id}               a report's build: each stage's state
    DELETE /api/jobs/{doc_id}             take a report waiting in line out of it
    GET  /api/status                      whether the OpenRouter key is set (never its value)
    GET  /api/estimates                   a build's seconds and cost a page, measured on the
                                          reports built (esg.estimates); null for too few
    GET  /api/judged                      the answers and summary bullets the jury judged in
                                          the evaluation runs (esg.eval.judged), and the app's
                                          answers it was asked about (`app`, esg.qa.jury)

With `ESG_WEB_DIST` set to the built web app (web/dist), it also serves the app itself, as in
the Docker image; in development Vite serves it and forwards /api here.
"""

from __future__ import annotations

import csv
import io
import json
import os
import sqlite3
from collections.abc import Iterator
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from esg import paths, tracing, viewer
from esg.api.jobs import Busy, Jobs
from esg.extraction.schema import load_schema
from esg.ingestion import upload
from esg.ingestion.manifest import Report, load_companies, load_reports
from esg.storage import queries

COVERAGE = {"environment only": ["E"], "E, S and G": ["E", "S", "G"]}
MAX_SCALE = 4.0  # 288 dpi: the page viewer's sharpest zoom on a dense screen
MAX_UPLOAD_BYTES = 150 * 1024 * 1024
NO_KEY = "OPENROUTER_API_KEY is not set: add it to .env"
NO_JURY_KEY = "Asking the jury needs OPENROUTER_API_KEY: add it to .env"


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
        from esg.extraction.llm import secret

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


class AskedBefore(BaseModel):
    question: str = Field(max_length=1000)
    answer: str = Field(max_length=4000)


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=1000)
    doc_ids: list[str] = Field(min_length=1, max_length=25)
    # the conversation's earlier turns, oldest first, so a follow-up can be understood
    history: list[AskedBefore] = Field(default=[], max_length=10)
    # the conversation's id (a UUID the browser makes): the server keeps its turns; `history`
    # stands in when the server holds none (a restart, another instance)
    conversation_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9-]{8,64}$")


class Source(BaseModel):
    doc_id: str = Field(pattern=r"^[a-z0-9_]{3,80}$")
    page: int = Field(ge=1, le=5000)


class FeedbackRequest(BaseModel):
    verdict: Literal["right", "wrong"]
    question: str = Field(min_length=1, max_length=1000)
    understood_as: str | None = Field(default=None, max_length=1000)
    answer: str = Field(max_length=4000)
    found: bool | None = None
    doc_ids: list[str] = Field(min_length=1, max_length=25)
    sources: list[Source] = Field(default=[], max_length=40)
    conversation_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9-]{8,64}$")
    note: str = Field(default="", max_length=1000)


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


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="ESG Intelligence Assistant", docs_url="/api/docs",
                  openapi_url="/api/openapi.json")  # fmt: skip
    app.state.settings = settings or Settings()
    app.state.jobs = Jobs(app.state.settings.run_document, app.state.settings.stage_names)
    if tracing.wanted():  # ESG_TRACING=1: every question's steps go to MLflow (esg.tracing)
        tracing.enable()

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
                                              "element_id", "bbox", "flags", "doc_id")}
                           | {"year": year, "written": queries.written(r),
                              "report_year": info[r["doc_id"]]["fiscal_year"],
                              "restated": [o | {"report_year": info[o["doc_id"]]["fiscal_year"]}
                                           for o in r["restated"]]}
                           for year, r in rows.items()],
            })  # fmt: skip
        m = schema.metrics[metric]
        return {"metric": metric, "name": m.name, "unit": schema.dimensions[m.dimension].unit,
                "series": series}  # fmt: skip

    def prepared(request: Request, body: AskRequest) -> tuple[Any, Any, list[Any]]:
        """The question's chunks, search and history; 409 for a report not indexed yet."""
        for doc_id in body.doc_ids:
            if not known(request, doc_id)["indexed"]:
                raise HTTPException(409, f"{doc_id} is not indexed yet: run the pipeline")
        from esg.qa.understand import Turn

        chunks, retriever = index_of(tuple(body.doc_ids), cfg(request).chunk_dir)
        return chunks, retriever, [Turn(t.question, t.answer) for t in body.history]

    def answered(
        request: Request, body: AskRequest, understood: Any, out: Any, chunks: Any
    ) -> dict[str, Any]:
        asked = understood.question
        return answer_json(out, {c.chunk_id: c for c in chunks}) | {
            "understood_as": asked if asked.strip() != body.question.strip() else None,
            "off_topic": understood.kind == "off_topic",
            "answer_id": for_jury(request, body, understood, out),
        }

    def for_jury(request: Request, body: AskRequest, understood: Any, out: Any) -> str | None:
        """Keep the answer with the text it was given, so the jury can be asked about it; None
        for an answer with nothing to judge, or when it cannot be kept (the answer still goes)."""
        from esg.qa import jury

        context = getattr(out, "context_text", None)
        if understood.kind == "off_topic" or not out.valid or not isinstance(context, str):
            return None
        system = "graph" if hasattr(out, "route") else "chain"
        try:
            return jury.keep(understood.question, out.answer, out.found, body.doc_ids, system,
                             context, cfg(request).jury)  # fmt: skip
        except (OSError, sqlite3.Error):
            return None

    @app.post("/api/ask")
    def ask(request: Request, body: AskRequest) -> dict[str, Any]:
        from esg.qa import ask as qa

        chunks, retriever, history = prepared(request, body)
        understood, out = qa.answer_in_conversation(
            body.question, body.doc_ids, history, chunks, retriever,
            conversation_id=body.conversation_id,
        )  # fmt: skip
        return answered(request, body, understood, out, chunks)

    @app.post("/api/ask/stream")
    def ask_stream(request: Request, body: AskRequest) -> StreamingResponse:
        """The same answer as /api/ask, with each step sent as it ends (server-sent events):
        {"type": "step", "step": "understand"} ..., then {"type": "answer", ...} or
        {"type": "error", "message": ...}."""
        from esg.qa import ask as qa

        chunks, retriever, history = prepared(request, body)

        def events() -> Iterator[str]:
            stream = qa.stream_in_conversation(
                body.question, body.doc_ids, history, chunks, retriever, body.conversation_id
            )
            for kind, value in stream:
                if kind == "step":
                    event = {"type": "step", "step": value}
                elif kind == "done":
                    event = {"type": "answer"} | answered(request, body, *value, chunks)
                else:
                    event = {"type": "error", "message": f"{type(value).__name__}: {value}"}
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

        headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        return StreamingResponse(events(), media_type="text/event-stream", headers=headers)

    @app.get("/api/conversations/{conversation_id}")
    def conversation(conversation_id: str) -> dict[str, Any]:
        """The turns the server keeps for a conversation, oldest first."""
        from esg.qa import memory

        turns = memory.turns(conversation_id)
        return {"conversation_id": conversation_id,
                "turns": [{"question": t.question, "answer": t.answer} for t in turns]}  # fmt: skip

    @app.post("/api/feedback", status_code=201)
    def feedback(request: Request, body: FeedbackRequest) -> dict[str, int]:
        """Keep a reader's mark on an answer (esg.qa.feedback)."""
        from esg.qa import feedback as marks

        mark = marks.Mark(
            verdict=body.verdict, question=body.question, answer=body.answer,
            doc_ids=body.doc_ids, sources=[s.model_dump() for s in body.sources],
            understood_as=body.understood_as, found=body.found,
            conversation_id=body.conversation_id, note=body.note.strip(),
        )  # fmt: skip
        path = cfg(request).feedback
        return {"id": marks.record(mark) if path is None else marks.record(mark, path)}

    @app.post("/api/answers/{answer_id}/jury")
    def ask_jury(request: Request, answer_id: str) -> dict[str, Any]:
        """Ask the jury about an answer the app gave (esg.qa.jury); the verdict it gave before,
        when it was asked already, at no cost."""
        from esg.qa import jury

        path = cfg(request).jury
        found = jury.kept(answer_id, path)
        if found is None:
            raise HTTPException(404, "This answer is no longer kept: ask the question again")
        kept_verdict = jury.verdict_of(found, path)
        if kept_verdict is not None:
            return kept_verdict
        if not cfg(request).has_key():
            raise HTTPException(409, NO_JURY_KEY)
        return jury.judge(found, path=path)

    @app.delete("/api/reports/{doc_id}")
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

    @app.post("/api/uploads")
    async def receive_upload(request: Request) -> dict[str, Any]:
        data = await request.body()
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "the PDF is larger than 150 MB")
        if not data.startswith(b"%PDF"):
            raise HTTPException(422, "not a PDF file")
        return await run_in_threadpool(inspect_upload, cfg(request), data)

    @app.post("/api/uploads/{upload_id}", status_code=202)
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

    @app.post("/api/reports/{doc_id}/process", status_code=202)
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

    @app.get("/api/jobs")
    def jobs(request: Request) -> list[dict[str, Any]]:
        return [job.json() for job in request.app.state.jobs.all()]

    @app.delete("/api/jobs/{doc_id}")
    def cancel(request: Request, doc_id: str) -> dict[str, Any]:
        try:
            return request.app.state.jobs.cancel(doc_id).json()
        except Busy as e:
            raise HTTPException(409, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, f"{doc_id} is not waiting to be built") from e

    @app.get("/api/estimates")
    def estimates(request: Request) -> dict[str, Any] | None:
        from esg import estimates as measured

        found = measured.measure(cfg(request).processed)
        return found.json() if found else None

    @app.get("/api/judged")
    def judged(request: Request) -> dict[str, Any]:
        """The answers and summary bullets a jury of three model families judged, and the app's
        answers it was asked about (none when the store cannot be read)."""
        from esg.eval import judged as recorded
        from esg.qa import jury

        try:
            app_answers = jury.asked(cfg(request).jury)
        except (OSError, sqlite3.Error):
            app_answers = []
        return recorded.load(cfg(request).judged) | {"app": app_answers}

    @app.get("/api/status")
    def status(request: Request) -> dict[str, bool]:
        return {"key": cfg(request).has_key()}

    def need_key(request: Request) -> None:
        """Refuse a build the models cannot run: it would parse for minutes, then fail."""
        if not cfg(request).has_key():
            raise HTTPException(409, NO_KEY)

    @app.get("/api/jobs/{doc_id}")
    def job(request: Request, doc_id: str) -> dict[str, Any]:
        found = request.app.state.jobs.get(doc_id)
        if found is None:
            raise HTTPException(404, f"{doc_id} is not being processed")
        return found.json()

    def start(request: Request, doc_id: str, gates: bool = False) -> dict[str, Any]:
        """Put a report in line to be built; the same job while it waits or is being built."""
        return request.app.state.jobs.add(doc_id, gates).json()

    if dist := app.state.settings.web_dist:
        serve_web(app, dist)
    return app


def serve_web(app: FastAPI, dist: Path) -> None:
    """Serve the built web app: its files as they are, any other path (a screen of the app,
    such as /compare) as index.html, so the app's router shows it. Added after the API's routes,
    so these come first."""
    root = dist.resolve()
    if not (root / "index.html").is_file():
        raise FileNotFoundError(f"no built web app in {dist}: run `npm --prefix web run build`")

    @app.get("/{path:path}", include_in_schema=False)
    def web(path: str) -> FileResponse:
        if path.startswith("api/"):
            raise HTTPException(404, f"no such API route: /{path}")
        file = (root / path).resolve()
        if path and file.is_file() and root in file.parents:
            return FileResponse(file)
        return FileResponse(root / "index.html")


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
                    "change_pct": change, "change_pp": points})  # fmt: skip
    return out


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
        "route": getattr(out, "route", None), "verified": getattr(out, "verified", False),
        "unverified": list(getattr(out, "unverified", ())), "seconds": out.seconds,
        "valid": out.valid, "citations": cited,
    }  # fmt: skip


app = create_app()
