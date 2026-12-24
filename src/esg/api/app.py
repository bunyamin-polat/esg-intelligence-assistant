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

The routes are in `reports` (show the library), `answers` (ask, feedback, jury) and `builds`
(upload, build, remove); `library` holds what they share.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from esg import tracing
from esg.api import answers, builds, reports
from esg.api.jobs import Jobs
from esg.api.library import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="ESG Intelligence Assistant", docs_url="/api/docs",
                  openapi_url="/api/openapi.json")  # fmt: skip
    app.state.settings = settings or Settings()
    app.state.jobs = Jobs(app.state.settings.run_document, app.state.settings.stage_names)
    if tracing.wanted():  # ESG_TRACING=1: every question's steps go to MLflow (esg.tracing)
        tracing.enable()

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    for routes in (reports, answers, builds):
        app.include_router(routes.router)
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


app = create_app()
