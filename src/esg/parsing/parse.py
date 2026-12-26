"""Stage `parse`: convert each active PDF with Docling -> data/processed/docling/.

For every report the pipeline builds (or given with `--docs`) the stage writes three
files:

- `<doc_id>.json`: the lossless DoclingDocument (text, tables with their cells, pictures with
  their predicted class, page numbers and bounding boxes)
- `<doc_id>.md`: a Markdown export for reading
- `<doc_id>.meta.json`: PDF sha256, Docling version and options, duration, peak memory and
  the number of items per label

Parsing is the slowest step, so a document is skipped when its outputs exist and were made
from the same PDF (sha256) with the same Docling version and options.
"""

from __future__ import annotations

import argparse
import csv
import json
import resource
import sys
import time
from collections import Counter
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any

import yaml
from docling_core.types.doc import ContentLayer, DoclingDocument, PictureItem

from esg import paths
from esg.ingestion.manifest import load_reports
from esg.stages import each_document, only_run

OUT_DIR = paths.PROCESSED / "docling"

# Docling settings, kept as plain data so the skip rule can compare them.
OPTIONS: dict[str, Any] = {
    "do_ocr": False,  # every report has a text layer; OCR would only add misread digits
    "do_table_structure": True,
    "table_mode": "accurate",
    "do_cell_matching": True,
    "do_picture_classification": True,  # tells charts apart from photos, logos and icons
    "generate_picture_images": False,  # page numbers and boxes are enough; no pixels stored
    "do_picture_description": False,
    "do_chart_extraction": False,  # numbers come from tables and text, not from a VLM
}


class ParseError(RuntimeError):
    """Docling did not convert a document completely."""


@dataclass(frozen=True)
class Outputs:
    json: Path
    markdown: Path
    meta: Path

    @classmethod
    def for_doc(cls, doc_id: str, out_dir: Path = OUT_DIR) -> Outputs:
        return cls(
            json=out_dir / f"{doc_id}.json",
            markdown=out_dir / f"{doc_id}.md",
            meta=out_dir / f"{doc_id}.meta.json",
        )


def is_up_to_date(outputs: Outputs, sha256: str, docling_version: str) -> bool:
    """True when all outputs exist and came from this PDF, Docling version and OPTIONS."""
    if not (outputs.json.exists() and outputs.markdown.exists() and outputs.meta.exists()):
        return False
    meta = json.loads(outputs.meta.read_text(encoding="utf-8"))
    return (
        meta.get("pdf_sha256") == sha256
        and meta.get("docling_version") == docling_version
        and meta.get("options") == OPTIONS
    )


def build_converter() -> Any:
    """A Docling converter with OPTIONS. Docling is imported here: it is the heavy parse group."""
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, TableFormerMode
    from docling.document_converter import DocumentConverter, PdfFormatOption

    options = PdfPipelineOptions(
        do_ocr=OPTIONS["do_ocr"],
        do_table_structure=OPTIONS["do_table_structure"],
        do_picture_classification=OPTIONS["do_picture_classification"],
        generate_picture_images=OPTIONS["generate_picture_images"],
        do_picture_description=OPTIONS["do_picture_description"],
        do_chart_extraction=OPTIONS["do_chart_extraction"],
    )
    options.table_structure_options.mode = TableFormerMode(OPTIONS["table_mode"])
    options.table_structure_options.do_cell_matching = OPTIONS["do_cell_matching"]
    return DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
    )


def convert(converter: Any, pdf_path: Path) -> DoclingDocument:
    from docling.datamodel.base_models import ConversionStatus

    result = converter.convert(pdf_path)
    if result.status != ConversionStatus.SUCCESS:
        errors = "; ".join(error.error_message for error in result.errors) or result.status.value
        raise ParseError(f"{pdf_path.name}: {errors}")
    return result.document


def summarize(doc: DoclingDocument) -> dict[str, dict[str, int]]:
    """Items per label in every content layer (page headers too), and picture classes."""
    items = [item for item, _ in doc.iterate_items(included_content_layers=set(ContentLayer))]
    labels = Counter(item.label.value for item in items)
    pictures = Counter(
        item.meta.classification.get_main_prediction().class_name
        if item.meta and item.meta.classification
        else "unclassified"
        for item in items
        if isinstance(item, PictureItem)
    )
    return {
        "labels": dict(sorted(labels.items())),
        "picture_classes": dict(sorted(pictures.items())),
    }


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".part")
    try:
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def write_outputs(
    doc: DoclingDocument,
    outputs: Outputs,
    *,
    doc_id: str,
    sha256: str,
    docling_version: str,
    seconds: float,
    peak_rss_mb: float,
) -> dict[str, Any]:
    outputs.json.parent.mkdir(parents=True, exist_ok=True)
    meta = {
        "doc_id": doc_id,
        "pdf_sha256": sha256,
        "docling_version": docling_version,
        "options": OPTIONS,
        "n_pages": len(doc.pages),
        "seconds": round(seconds, 1),
        "peak_rss_mb": peak_rss_mb,
        **summarize(doc),
    }
    write_atomic(outputs.json, json.dumps(doc.export_to_dict(), ensure_ascii=False))
    write_atomic(outputs.markdown, doc.export_to_markdown())
    # Meta goes last: an interrupted run leaves no meta that matches, so it is parsed again.
    write_atomic(outputs.meta, json.dumps(meta, indent=2, ensure_ascii=False) + "\n")
    return meta


def peak_rss_mb() -> float:
    """Peak resident memory of this process (ru_maxrss is bytes on macOS, KiB on Linux)."""
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / (1 << 20) if sys.platform == "darwin" else peak / (1 << 10), 1)


def parse_pdf(
    pdf_path: Path, doc_id: str, sha256: str, converter: Any, out_dir: Path = OUT_DIR
) -> dict[str, Any]:
    """Parse one PDF and write its outputs. An upload calls this directly, like the stage."""
    start = time.perf_counter()
    doc = convert(converter, pdf_path)
    return write_outputs(
        doc,
        Outputs.for_doc(doc_id, out_dir),
        doc_id=doc_id,
        sha256=sha256,
        docling_version=version("docling"),
        seconds=time.perf_counter() - start,
        peak_rss_mb=peak_rss_mb(),
    )


def active_docs(params: Path = paths.PARAMS) -> list[str]:
    return yaml.safe_load(params.read_text(encoding="utf-8")).get("active_docs", [])


def pipeline_docs(params: Path = paths.PARAMS) -> list[str]:
    """The reports a stage builds by default: params.yaml `active_docs`, then those uploaded
    through the app, so a change to the code, a prompt or a model reaches them too."""
    active = active_docs(params)
    uploaded = [r.doc_id for r in load_reports() if r.source == "upload"]
    return active + [d for d in uploaded if d not in active]


def select_docs(argv: list[str] | None = None, params: Path = paths.PARAMS) -> list[str]:
    """The doc_ids given with `--docs`, else every report the pipeline builds."""
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--docs", nargs="+", metavar="DOC_ID", help="run these reports instead of all"
    )
    docs = parser.parse_args(argv).docs
    if not docs:
        return pipeline_docs(params)
    unknown = sorted(set(docs) - {report.doc_id for report in load_reports()})
    if unknown:
        parser.error(f"not in data/manifest.csv or the uploads: {', '.join(unknown)}")
    return docs


def registry_sha256(registry: Path = paths.REGISTRY) -> dict[str, str]:
    with registry.open(newline="", encoding="utf-8") as f:
        return {row["doc_id"]: row["sha256"] for row in csv.DictReader(f)}


def main(argv: list[str] | None = None, out_dir: Path = OUT_DIR) -> int:
    reports = {report.doc_id: report for report in load_reports()}
    sha256 = registry_sha256()
    docling_version = version("docling")
    converter = None

    def work(doc_id: str) -> None:
        nonlocal converter
        if is_up_to_date(Outputs.for_doc(doc_id, out_dir), sha256[doc_id], docling_version):
            print(f"{doc_id}: up to date, skipped")
            return
        if converter is None:
            converter = build_converter()  # models load only when there is work to do
        meta = parse_pdf(reports[doc_id].pdf_path(), doc_id, sha256[doc_id], converter, out_dir)
        print(
            f"{doc_id}: {meta['n_pages']} pages in {meta['seconds']} s, "
            f"peak memory {meta['peak_rss_mb']} MB -> {out_dir}"
        )

    with only_run("parse"):
        return each_document(select_docs(argv), work)


if __name__ == "__main__":
    sys.exit(main())
