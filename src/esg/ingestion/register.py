"""Stage `register`: compute facts about every downloaded PDF -> data/interim/registry.csv.

The registry holds computed facts (hashes, page counts, dates, cover text); the manifest
holds the human-curated ones. validate.py cross-checks the two.
"""

from __future__ import annotations

import csv
import hashlib
import logging
import re
import sys
from pathlib import Path

from pypdf import PageObject, PdfReader

from esg import paths

FIELDS: tuple[str, ...] = (
    "doc_id",
    "source",
    "sha256",
    "size_bytes",
    "n_pages",
    "pdf_created",
    "pdf_modified",
    "cover_text",
    "text_fingerprint",
)
FINGERPRINT_PAGES = 3
COVER_CHARS = 200
_PDF_DATE = re.compile(r"D:(\d{4})(\d{2})(\d{2})")

# pypdf logs a warning for every minor PDF syntax quirk; real reports have plenty.
logging.getLogger("pypdf").setLevel(logging.ERROR)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def normalize_text(text: str) -> str:
    """Lowercase alphanumeric tokens joined by single spaces."""
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def text_fingerprint(pages_text: list[str]) -> str:
    """Hash of the normalized text of the first pages.

    Equal for the same report even when the file bytes differ (re-export, new metadata), so
    uploads of an already registered report can be recognised. Empty when the pages carry
    no extractable text (scanned PDFs).
    """
    normalized = normalize_text(" ".join(pages_text[:FINGERPRINT_PAGES]))
    return hashlib.sha256(normalized.encode()).hexdigest()[:16] if normalized else ""


def pdf_date(value: object) -> str:
    """'D:20250611...' (PDF date string) -> '2025-06-11'; '' when absent or malformed."""
    match = _PDF_DATE.match(str(value or ""))
    return f"{match[1]}-{match[2]}-{match[3]}" if match else ""


def register_pdf(path: Path, source: str) -> dict[str, str | int]:
    reader = PdfReader(path)
    first_pages = [_page_text(page) for page in reader.pages[:FINGERPRINT_PAGES]]
    metadata = reader.metadata or {}
    return {
        "doc_id": path.stem,
        "source": source,
        "sha256": sha256_file(path),
        "size_bytes": path.stat().st_size,
        "n_pages": len(reader.pages),
        "pdf_created": pdf_date(metadata.get("/CreationDate")),
        "pdf_modified": pdf_date(metadata.get("/ModDate")),
        "cover_text": " ".join(first_pages[0].split())[:COVER_CHARS] if first_pages else "",
        "text_fingerprint": text_fingerprint(first_pages),
    }


def write_registry(rows: list[dict[str, str | int]], out: Path) -> None:
    """Write to a .part file first, so an interrupted run never leaves a half-written registry."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".part")
    try:
        with tmp.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(sorted(rows, key=lambda row: str(row["doc_id"])))
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)


def main(raw_dir: Path = paths.RAW / "official", out: Path = paths.REGISTRY) -> int:
    rows = [register_pdf(pdf, source=raw_dir.name) for pdf in sorted(raw_dir.glob("*.pdf"))]
    write_registry(rows, out)
    print(f"registered {len(rows)} PDFs -> {out}")
    return 0


def _page_text(page: PageObject) -> str:
    # Text extraction can fail on unusual content streams; such a page counts as empty
    # rather than failing the whole stage.
    try:
        return page.extract_text() or ""
    except Exception:
        return ""


if __name__ == "__main__":
    sys.exit(main())
