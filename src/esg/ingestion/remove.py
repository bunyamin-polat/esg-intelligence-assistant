"""Take a report out of the library (`DELETE /api/reports/{doc_id}`), the reverse of
`esg.ingestion.upload.add` and of a build.

What a report has built goes in every case: each build stage's output for it (each stage of
configs/pipeline.yaml writes under its own folder, `OUT_DIR`), its embeddings in the vector store,
and its rows in the database, which is built again from what is left.

An uploaded report goes as a whole: also its PDF, its catalogue row (data/uploads/manifest.csv),
its registry row, and a company that came with it and has no other upload. A report of the curated
catalogue stays in it, with its PDF: data/manifest.csv is kept by hand and versioned, and some
PDFs were fetched by hand from sites that refuse a download. Such a report is back to "not
processed" and can be built again.
"""

from __future__ import annotations

import csv
import importlib
import io
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from esg import paths
from esg.ingestion.manifest import load_reports
from esg.ingestion.register import read_registry, write_registry
from esg.parsing.parse import write_atomic


@dataclass(frozen=True)
class Removed:
    doc_id: str
    whole: bool  # an upload, gone with its PDF and catalogue row; else only its build
    files: int  # build outputs deleted
    vectors: int  # embeddings deleted


def stage_folders() -> list[Path]:
    """The folder each build stage writes a report's outputs to."""
    from esg.pipeline import document_stages

    modules = [importlib.import_module(stage.module) for stage in document_stages()]
    return [m.OUT_DIR for m in modules if isinstance(getattr(m, "OUT_DIR", None), Path)]


def outputs(doc_id: str, folders: Sequence[Path]) -> list[Path]:
    """A report's files in the stage folders: `<doc_id>.<ext>`, never another report whose id
    starts the same."""
    return sorted(
        p
        for folder in folders
        if folder.is_dir()
        for p in folder.iterdir()
        if p.is_file() and p.name.split(".", 1)[0] == doc_id
    )


def drop_vectors(doc_id: str, store: Any) -> int:
    found = store.get(where={"doc_id": doc_id}, include=[])["ids"]
    if found:
        store.delete(ids=found)
    return len(found)


def drop_row(manifest: Path, doc_id: str) -> None:
    with manifest.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields, rows = reader.fieldnames or [], list(reader)
    text = io.StringIO()
    writer = csv.DictWriter(text, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(r for r in rows if r["doc_id"] != doc_id)
    write_atomic(manifest, text.getvalue())


def drop_company(company_file: Path, company: str, uploads_left: Sequence[Any]) -> bool:
    """Forget a company an upload brought, once no upload of it is left."""
    if not company_file.is_file() or any(r.company == company for r in uploads_left):
        return False
    data = yaml.safe_load(company_file.read_text(encoding="utf-8")) or {}
    companies = data.get("companies") or {}
    if company not in companies:
        return False
    del companies[company]
    write_atomic(
        company_file,
        yaml.safe_dump(data | {"companies": companies}, sort_keys=False, allow_unicode=True),
    )
    return True


def remove(
    doc_id: str,
    raw_root: Path = paths.RAW,
    manifest: Path = paths.UPLOAD_MANIFEST,
    company_file: Path = paths.UPLOAD_COMPANIES,
    registry: Path = paths.REGISTRY,
    folders: Sequence[Path] | None = None,
    store: Any = None,
    rebuild: Callable[[], Any] | None = None,
) -> Removed:
    """Take `doc_id` out of the library; raises KeyError for a report the library does not hold."""
    report = next((r for r in load_reports(uploads=manifest) if r.doc_id == doc_id), None)
    if report is None:
        raise KeyError(doc_id)
    if store is None:
        from esg.indexing.index import store as vector_store

        store = vector_store()
    files = outputs(doc_id, stage_folders() if folders is None else folders)
    for path in files:
        path.unlink()
    vectors = drop_vectors(doc_id, store)
    whole = report.source == "upload"
    if whole:
        report.pdf_path(raw_root).unlink(missing_ok=True)
        drop_row(manifest, doc_id)
        write_registry([r for r in read_registry(registry) if r["doc_id"] != doc_id], registry)
        left = [r for r in load_reports(uploads=manifest) if r.source == "upload"]
        drop_company(company_file, report.company, left)
    if rebuild is None:
        from esg.storage.build_db import build

        rebuild = build
    rebuild()
    return Removed(doc_id, whole, len(files), vectors)
