"""Show parsed reports: render a PDF page with highlights, and read the clean stage's outputs.

A page is rendered on demand with pypdfium2 (about 10-20 ms per page), so the app never sends
a whole PDF to the browser. Boxes use the clean stage's convention: PDF points, top-left
origin, [left, top, right, bottom]. The Report Inspector uses this module, and so will the
Streamlit app when an entity, KPI or citation is clicked.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from PIL import Image, ImageDraw

from esg import paths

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
PAD = 3.0  # points around an element, for drawing and for clicks


@dataclass(frozen=True)
class Box:
    bbox: list[float]  # PDF points, top-left origin: [left, top, right, bottom]
    kind: str  # element type, picks the colour
    selected: bool = False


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


def find_text(pdf_path: Path, page_no: int, text: str) -> list[list[float]]:
    """Boxes of every whole-word occurrence of `text` on a page (1-based), one per line the
    occurrence spans; PDF points, top-left origin. Used to highlight an entity's name."""
    pdf = pdfium.PdfDocument(pdf_path)
    try:
        page = pdf[page_no - 1]
        height = page.get_height()
        textpage = page.get_textpage()
        searcher = textpage.search(text, match_case=True, match_whole_word=True)
        boxes = []
        while (found := searcher.get_next()) is not None:
            index, count = found
            for i in range(textpage.count_rects(index, count)):
                left, bottom, right, top = textpage.get_rect(i)
                boxes.append([left, height - top, right, height - bottom])
        searcher.close()
        textpage.close()
        return boxes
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


def element_at(items: list[dict[str, Any]], page_no: int, x: float, y: float) -> dict | None:
    """The smallest element (or figure) whose box on `page_no` contains the point, in PDF
    points, top-left origin. The smallest wins, so a text inside a figure beats the figure."""
    hits = []
    for item in items:
        for box in item.get("boxes", []):
            left, top, right, bottom = box["bbox"]
            if box["page"] == page_no and (
                left - PAD <= x <= right + PAD and top - PAD <= y <= bottom + PAD
            ):
                hits.append(((right - left) * (bottom - top), item))
    return min(hits, key=lambda hit: hit[0])[1] if hits else None


def display_text(element: dict[str, Any]) -> str:
    """Element text for people: no Markdown marks, and a table as its name and size."""
    kind, text = element["type"], element["text"]
    if kind == "table":
        name = element.get("title") or " › ".join(element["section_path"][-1:]) or "Table"
        return f"Table: {name} ({element['n_rows']} × {element['n_cols']})"
    if kind in ("title", "section_header"):
        return text.lstrip("#").strip()
    if kind == "list_item":  # the type column already says it is a list item
        return re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", text)
    return text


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
