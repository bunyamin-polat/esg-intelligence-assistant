"""Show parsed reports: render a PDF page with highlights, and read the clean stage's outputs.

A page is rendered on demand with pypdfium2 (about 10-20 ms per page), so the app never sends
a whole PDF to the browser. Boxes use the clean stage's convention: PDF points, top-left
origin, [left, top, right, bottom]. The web app's backend (esg.api) uses it to show the page of
an entity, KPI or citation with its boxes framed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from PIL import Image, ImageDraw

from esg import paths
from esg.pdf_lock import PDFIUM

CLEAN_DIR = paths.PROCESSED / "clean"

# Highlighter colour per element type (RGB), drawn translucent over the page.
TYPE_COLORS: dict[str, tuple[int, int, int]] = {
    "title": (59, 130, 246),
    "section_header": (59, 130, 246),
    "text": (250, 204, 21),
    "paragraph": (250, 204, 21),
    "list_item": (20, 184, 166),
    "table": (34, 197, 94),
    "caption": (249, 115, 22),
    "footnote": (249, 115, 22),
    "figure_text": (168, 85, 247),
    "picture_text": (168, 85, 247),
    "figure": (168, 85, 247),
}
FILL_ALPHA = {"table": 45, "figure": 35}  # large areas lighter, so their text stays readable
DEFAULT_ALPHA = 80
HIGHLIGHT = (220, 38, 38)
PAD = 3.0  # points around an element


@dataclass(frozen=True)
class Box:
    bbox: list[float]  # PDF points, top-left origin: [left, top, right, bottom]
    kind: str  # element type, picks the colour
    selected: bool = False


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


def draw_highlights(image: Image.Image, boxes: list[Box], scale: float = 2.0) -> Image.Image:
    """A copy of `image` with each box filled in its translucent type colour, like a
    highlighter; the selected box gets a red fill and frame. Large areas are drawn first."""
    canvas = image.convert("RGBA")
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    def area(box: Box) -> float:
        left, top, right, bottom = box.bbox
        return (right - left) * (bottom - top)

    for box in sorted(boxes, key=lambda b: (b.selected, -area(b))):
        left, top, right, bottom = (v * scale for v in box.bbox)
        rect = [left - PAD * scale, top - PAD * scale, right + PAD * scale, bottom + PAD * scale]
        if box.selected:
            draw.rectangle(rect, fill=(*HIGHLIGHT, 60), outline=(*HIGHLIGHT, 255), width=3)
        else:
            color = TYPE_COLORS.get(box.kind, (128, 128, 128))
            draw.rectangle(rect, fill=(*color, FILL_ALPHA.get(box.kind, DEFAULT_ALPHA)))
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
