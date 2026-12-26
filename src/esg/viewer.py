"""Show parsed reports: render a PDF page with highlights, and read the clean stage's outputs.

A page is rendered on demand with pypdfium2 (about 10-20 ms per page), so the app never sends
a whole PDF to the browser. Boxes use the clean stage's convention: PDF points, top-left
origin, [left, top, right, bottom]. The web app's backend (esg.api) uses it to show the page of
an entity, KPI or citation with its boxes framed.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from PIL import Image, ImageDraw

from esg import paths
from esg.pdf_lock import PDFIUM

CLEAN_DIR = paths.PROCESSED / "clean"

HIGHLIGHT = (220, 38, 38)
PAD = 3.0  # points around a box

Box = Sequence[float]  # PDF points, top-left origin: [left, top, right, bottom]


def page_count(pdf_path: Path) -> int:
    with PDFIUM:
        pdf = pdfium.PdfDocument(pdf_path)
        try:
            return len(pdf)
        finally:
            pdf.close()


def render_page(pdf_path: Path, page_no: int, scale: float = 2.0) -> Image.Image:
    """One page (1-based, as in the clean output) as an RGB image; scale 2.0 is 144 dpi."""
    with PDFIUM:
        pdf = pdfium.PdfDocument(pdf_path)
        try:
            return pdf[page_no - 1].render(scale=scale).to_pil().convert("RGB")
        finally:
            pdf.close()


def draw_highlights(image: Image.Image, boxes: Sequence[Box], scale: float = 2.0) -> Image.Image:
    """A copy of `image` with each box framed in red and tinted, like a highlighter."""
    canvas = image.convert("RGBA")
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for box in boxes:
        left, top, right, bottom = (v * scale for v in box)
        rect = [left - PAD * scale, top - PAD * scale, right + PAD * scale, bottom + PAD * scale]
        draw.rectangle(rect, fill=(*HIGHLIGHT, 60), outline=(*HIGHLIGHT, 255), width=3)
    return Image.alpha_composite(canvas, overlay).convert("RGB")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def read_clean(doc_id: str, clean_dir: Path = CLEAN_DIR) -> tuple[list[dict], list[dict]]:
    """Elements and data figures written by the clean stage for one report."""
    elements = read_jsonl(clean_dir / f"{doc_id}.jsonl")
    figures = read_jsonl(clean_dir / f"{doc_id}.figures.jsonl")
    return elements, figures
