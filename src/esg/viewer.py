"""Show parsed reports: render a PDF page with boxes, and read the clean stage's outputs.

A page is rendered on demand with pypdfium2 (about 10-20 ms per page), so the app never sends
a whole PDF to the browser. Boxes use the clean stage's convention: PDF points, top-left
origin, [left, top, right, bottom]. The Report Inspector uses this module, and so will the
Streamlit app when an entity, KPI or citation is clicked.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from PIL import Image, ImageDraw

from esg import paths

CLEAN_DIR = paths.PROCESSED / "clean"

# Outline colour per element type (RGB).
TYPE_COLORS: dict[str, tuple[int, int, int]] = {
    "title": (37, 99, 235),
    "section_header": (37, 99, 235),
    "text": (115, 115, 115),
    "paragraph": (115, 115, 115),
    "list_item": (13, 148, 136),
    "table": (22, 163, 74),
    "caption": (234, 88, 12),
    "footnote": (234, 88, 12),
    "figure_text": (147, 51, 234),
    "figure": (147, 51, 234),
}
HIGHLIGHT = (220, 38, 38)


@dataclass(frozen=True)
class Box:
    bbox: list[float]  # PDF points, top-left origin: [left, top, right, bottom]
    color: tuple[int, int, int]
    highlight: bool = False


def page_count(pdf_path: Path) -> int:
    pdf = pdfium.PdfDocument(pdf_path)
    try:
        return len(pdf)
    finally:
        pdf.close()


def render_page(pdf_path: Path, page_no: int, scale: float = 2.0) -> Image.Image:
    """One page (1-based, as in the clean output) as an RGB image; scale 2.0 is 144 dpi."""
    pdf = pdfium.PdfDocument(pdf_path)
    try:
        return pdf[page_no - 1].render(scale=scale).to_pil().convert("RGB")
    finally:
        pdf.close()


def draw_boxes(image: Image.Image, boxes: list[Box], scale: float = 2.0) -> Image.Image:
    """A copy of `image` with the boxes drawn; highlighted boxes get a thick red frame."""
    canvas = image.convert("RGBA")
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for box in sorted(boxes, key=lambda b: b.highlight):  # highlights are drawn last
        left, top, right, bottom = (v * scale for v in box.bbox)
        rect = [left - 3, top - 3, right + 3, bottom + 3]
        if box.highlight:
            draw.rectangle(rect, fill=(*HIGHLIGHT, 40), outline=(*HIGHLIGHT, 255), width=5)
        else:
            draw.rectangle(rect, outline=(*box.color, 200), width=2)
    return Image.alpha_composite(canvas, overlay).convert("RGB")


def available_docs(clean_dir: Path = CLEAN_DIR) -> list[str]:
    return sorted(
        p.name.removesuffix(".jsonl")
        for p in clean_dir.glob("*.jsonl")
        if not p.name.endswith(".figures.jsonl")
    )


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


def table_rows(cells: list[dict[str, Any]]) -> list[list[str]]:
    """Cell records of a clean table as rows of text; a spanning cell fills every slot."""
    if not cells:
        return []
    n_rows = max(c["row"] + c.get("row_span", 1) for c in cells)
    n_cols = max(c["col"] + c.get("col_span", 1) for c in cells)
    grid = [[""] * n_cols for _ in range(n_rows)]
    for c in cells:
        for r in range(c["row"], c["row"] + c.get("row_span", 1)):
            for col in range(c["col"], c["col"] + c.get("col_span", 1)):
                grid[r][col] = c["text"]
    kept = sorted({c["row"] for c in cells})  # rows dropped by clean have no cells
    return [grid[r] for r in kept]
