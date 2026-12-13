"""Stage `clean`: keep the content of each parsed report, with its original position.

Reads data/processed/docling/<doc_id>.json for every doc_id in params.yaml `active_docs` (or
given with `--docs`) and writes three files to data/processed/clean/:

- `<doc_id>.jsonl`: one element per line in reading order (headings, paragraphs, list items,
  footnotes, captions, tables, text inside data figures and on large photos), each with its
  original PDF page,
  bounding box (top-left origin, PDF points), page size, section path and Docling reference
- `<doc_id>.figures.jsonl`: the data figures (charts, flow charts, maps) with page, box, class
  and caption; no pixels are stored
- `<doc_id>.md`: the kept elements as Markdown with page markers, for reading

Dropped: page headers and footers (the navigation menu lives there), the table of contents,
decorative pictures (photos, logos, icons and other small images), and table rows inside the
navigation band. Text set on a large photo or full-page image stays as `picture_text`, because
reports put KPI callouts and certificates there; the text inside logos, signatures, icons and
small pictures is dropped. Captions stay even when their picture is dropped, because a
signature's caption holds the CEO's name and title. Pages are never renumbered.
"""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from docling_core.types.doc import (
    BoundingBox,
    ContentLayer,
    DocItem,
    DoclingDocument,
    PictureItem,
    TableItem,
    TextItem,
)

from esg import paths
from esg.parsing.parse import OUT_DIR as DOCLING_DIR
from esg.parsing.parse import select_docs, write_atomic
from esg.stages import each_document, only_run

OUT_DIR = paths.PROCESSED / "clean"

TEXT_LABELS = frozenset(
    {"title", "section_header", "text", "paragraph", "list_item", "footnote", "caption"}
)
DATA_FIGURE_CLASSES = frozenset(
    {
        "bar_chart",
        "line_chart",
        "pie_chart",
        "scatter_plot",
        "box_plot",
        "flow_chart",
        "geographical_map",
        "topographical_map",
        "table",
    }
)
MIN_FIGURE_AREA = 0.02  # share of the page: charts take 11-19 % in the pilot, icons 0.1 %
# Text per page below which a report has no text layer: the 25 reports of the corpus hold 2,200 to
# 5,500 characters a page, a scanned PDF almost none. OCR is off (esg.parsing.parse), so such a
# report is stopped with a reason instead of giving empty outputs.
MIN_TEXT_PER_PAGE = 100
# Pictures whose inner text is a label, not content: a brand name, a scribbled name (the
# caption holds it) or an icon's word.
LABEL_PICTURE_CLASSES = frozenset({"logo", "signature", "icon"})
HEADER_ZONE = 0.15  # page headers that define the navigation band sit in the top 15 %
BAND_TOLERANCE = 2.0  # points
MAX_TITLE_CHARS = 60  # a longer full-width first row is merged table rows, not a heading


@dataclass
class Result:
    elements: list[dict[str, Any]] = field(default_factory=list)
    figures: list[dict[str, Any]] = field(default_factory=list)
    dropped: Counter[str] = field(default_factory=Counter)


def page_size(doc: DoclingDocument, page_no: int) -> tuple[float, float]:
    size = doc.pages[page_no].size
    return size.width, size.height


def top_left(bbox: BoundingBox, page_height: float) -> list[float]:
    box = bbox.to_top_left_origin(page_height)
    return [round(box.l, 1), round(box.t, 1), round(box.r, 1), round(box.b, 1)]


def position(doc: DoclingDocument, item: DocItem) -> dict[str, Any]:
    """Original page, box and page size; `boxes` lists every page an item spans."""
    boxes = [
        {"page": prov.page_no, "bbox": top_left(prov.bbox, page_size(doc, prov.page_no)[1])}
        for prov in item.prov
    ]
    first = boxes[0]["page"]
    return {
        "page": first,
        "bbox": boxes[0]["bbox"],
        "page_size": list(page_size(doc, first)),
        "boxes": boxes,
    }


def header_band(doc: DoclingDocument) -> tuple[float, float] | None:
    """Vertical band (top-left origin) of the page headers, where the navigation menu sits."""
    spans = []
    for item, _ in doc.iterate_items(included_content_layers={ContentLayer.FURNITURE}):
        if item.label.value != "page_header" or not item.prov:
            continue
        prov = item.prov[0]
        height = page_size(doc, prov.page_no)[1]
        box = prov.bbox.to_top_left_origin(height)
        if box.t < HEADER_ZONE * height:
            spans.append((box.t, box.b))
    if not spans:
        return None
    return min(t for t, _ in spans), max(b for _, b in spans)


def rows_in_band(table: TableItem, band: tuple[float, float], page_height: float) -> set[int]:
    """Table rows whose cells all lie in the navigation band (the menu swallowed by a table)."""
    rows: dict[int, list[BoundingBox]] = defaultdict(list)
    for cell in table.data.table_cells:
        if cell.bbox is None:
            continue
        box = cell.bbox.to_top_left_origin(page_height)
        for row in range(cell.start_row_offset_idx, cell.end_row_offset_idx):
            rows[row].append(box)
    top, bottom = band
    return {
        row
        for row, boxes in rows.items()
        if all(b.t >= top - BAND_TOLERANCE and b.b <= bottom + BAND_TOLERANCE for b in boxes)
    }


def swallowed_title(table: TableItem, dropped_rows: set[int]) -> str | None:
    """Text of a first kept row made of one full-width cell: a heading the table swallowed."""
    kept = [c for c in table.data.table_cells if c.start_row_offset_idx not in dropped_rows]
    if not kept:
        return None
    first_row = min(c.start_row_offset_idx for c in kept)
    cells = [c for c in kept if c.start_row_offset_idx == first_row]
    text = cells[0].text.strip() if len(cells) == 1 else ""
    if cells[0].col_span == table.data.num_cols and 0 < len(text) <= MAX_TITLE_CHARS:
        return text
    return None


def table_markdown(rows: list[list[str]]) -> str:
    if not rows:
        return ""

    def line(cells: list[str]) -> str:
        texts = (c.replace("|", "\\|").replace("\n", " ").strip() for c in cells)
        return "| " + " | ".join(texts) + " |"

    separator = "| " + " | ".join("---" for _ in rows[0]) + " |"
    return "\n".join([line(rows[0]), separator, *(line(r) for r in rows[1:])])


def picture_class(picture: PictureItem) -> tuple[str, float | None]:
    if picture.meta and picture.meta.classification:
        prediction = picture.meta.classification.get_main_prediction()
        return prediction.class_name, prediction.confidence
    return "unclassified", None


def area_share(doc: DoclingDocument, item: DocItem) -> float:
    prov = item.prov[0]
    width, height = page_size(doc, prov.page_no)
    box = prov.bbox
    return abs((box.r - box.l) * (box.t - box.b)) / (width * height)


def clean_text(text: str) -> str:
    """Drop control characters (the pilot's table of contents holds stray backspaces) and
    private-use characters (symbol-font glyphs such as Wingdings bullets or a logo, which mean
    nothing as text), and the space PDFs leave before a superscript mark ("NVIDIA DRIVE ™" ->
    "NVIDIA DRIVE™")."""
    text = "".join(
        ch for ch in text if ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Co")
    )
    text = re.sub(r" {2,}", " ", text)
    return re.sub(r"\s+([™®©])", r"\1", text).strip()


# Bullet glyphs that reports set as text (the pilot uses ">", Apple "♦"). An asterisk is not
# among them: at the start of a footnote it is the footnote's marker.
BULLETS = "•▪►»◦·○■□➢➤✓✔>–—♦◆●❖‣⁃∙"
LEADING_BULLET = re.compile(rf"^[{re.escape(BULLETS)}]\s+")
LIST_BULLET = re.compile(rf"^[{re.escape(BULLETS)}*-]\s+")


def text_markdown(item: TextItem) -> str:
    label = item.label.value
    if label == "title":
        return f"# {item.text}"
    if label == "section_header":
        return f"{'#' * min(getattr(item, 'level', 1) + 1, 6)} {item.text}"
    if label == "list_item":  # one Markdown marker; the report's own bullet glyph is dropped
        marker = getattr(item, "marker", "") or ""
        prefix = marker if marker[:1].isdigit() else "-"
        return f"{prefix} {LIST_BULLET.sub('', item.text)}"
    return LEADING_BULLET.sub("", item.text)


class _Cleaner:
    def __init__(self, doc: DoclingDocument, doc_id: str) -> None:
        self.doc = doc
        self.doc_id = doc_id
        self.result = Result()
        self.section: list[tuple[int, str]] = []
        self.emitted: set[str] = set()
        self.band = header_band(doc)
        self.toc_pages = {
            item.prov[0].page_no
            for item, _ in doc.iterate_items()
            if item.label.value == "document_index" and item.prov
        }

    def run(self) -> Result:
        furniture = self.doc.iterate_items(included_content_layers={ContentLayer.FURNITURE})
        self.result.dropped["page_header_or_footer"] = sum(1 for _ in furniture)
        for item, _ in self.doc.iterate_items(included_content_layers={ContentLayer.BODY}):
            if item.self_ref in self.emitted:
                continue
            if not isinstance(item, DocItem) or not item.prov:
                self.result.dropped["no_position"] += 1
            elif item.label.value == "document_index" or (
                isinstance(item, TableItem) and item.prov[0].page_no in self.toc_pages
            ):
                self.result.dropped["table_of_contents"] += 1
            elif isinstance(item, PictureItem):
                self.picture(item)
            elif isinstance(item, TableItem):
                self.table(item)
            elif isinstance(item, TextItem) and item.label.value in TEXT_LABELS:
                self.text(item)
            else:
                self.result.dropped[f"label_{item.label.value}"] += 1
        return self.result

    def add(
        self, item: DocItem, kind: str, text: str, bbox: list[float] | None = None, **extra: Any
    ) -> None:
        """Append an element; `bbox` replaces the item's box on its first page."""
        self.emitted.add(item.self_ref)
        where = position(self.doc, item)
        if bbox is not None:
            where["bbox"] = where["boxes"][0]["bbox"] = bbox
        self.result.elements.append(
            {
                "doc_id": self.doc_id,
                "element_id": item.self_ref,
                "type": kind,
                **where,
                "section_path": [title for _, title in self.section],
                "text": clean_text(text),
                **extra,
            }
        )

    def close_sections(self, level: int) -> None:
        """Leave every open section at `level` or deeper, before a new heading opens."""
        while self.section and self.section[-1][0] >= level:
            self.section.pop()

    def text(self, item: TextItem) -> None:
        if not clean_text(item.text):  # e.g. a lone logo glyph from a symbol font
            self.emitted.add(item.self_ref)
            self.result.dropped["empty_text"] += 1
            return
        label = item.label.value
        if label in ("title", "section_header"):
            level = 0 if label == "title" else getattr(item, "level", 1)
            self.close_sections(level)
            self.add(item, label, text_markdown(item))  # a heading's path holds its parents
            self.section.append((level, item.text))
        else:
            self.add(item, label, text_markdown(item))

    def captions(self, item: PictureItem | TableItem) -> None:
        for ref in item.captions:
            caption = ref.resolve(self.doc)
            if isinstance(caption, TextItem) and caption.prov and clean_text(caption.text):
                self.add(caption, "caption", caption.text, caption_of=item.self_ref)

    def table(self, table: TableItem) -> None:
        height = page_size(self.doc, table.prov[0].page_no)[1]
        dropped_rows = rows_in_band(table, self.band, height) if self.band else set()
        self.result.dropped["table_rows_in_navigation_band"] += len(dropped_rows)
        title = swallowed_title(table, dropped_rows)
        if title:  # a sibling of the latest heading, e.g. a section title inside the table
            level = self.section[-1][0] if self.section else 1
            self.close_sections(level)
            self.section.append((level, title))
        grid = table.data.grid
        rows = [
            [clean_text(cell.text) for cell in grid[i]]
            for i in range(len(grid))
            if i not in dropped_rows
        ]
        cells = [
            {
                "row": cell.start_row_offset_idx,
                "col": cell.start_col_offset_idx,
                "row_span": cell.row_span,
                "col_span": cell.col_span,
                "text": clean_text(cell.text),
                "column_header": cell.column_header,
                "row_header": cell.row_header,
                "bbox": top_left(cell.bbox, height) if cell.bbox else None,
            }
            for cell in table.data.table_cells
            if cell.start_row_offset_idx not in dropped_rows
        ]
        # Without the menu rows the table is smaller than Docling's box: use its cells' extent.
        boxes = [c["bbox"] for c in cells if c["bbox"]]
        shrunk = None
        if dropped_rows and boxes:
            shrunk = [
                min(b[0] for b in boxes),
                min(b[1] for b in boxes),
                max(b[2] for b in boxes),
                max(b[3] for b in boxes),
            ]
        self.add(
            table,
            "table",
            table_markdown(rows),
            bbox=shrunk,
            title=title,
            n_rows=table.data.num_rows,
            n_cols=table.data.num_cols,
            rows_dropped=sorted(dropped_rows),
            cells=cells,
        )
        self.captions(table)

    def picture(self, picture: PictureItem) -> None:
        self.emitted.add(picture.self_ref)
        cls, confidence = picture_class(picture)
        share = area_share(self.doc, picture)
        caption_refs = {ref.cref for ref in picture.captions}
        inner = [
            child
            for child, _ in self.doc.iterate_items(
                root=picture, traverse_pictures=True, included_content_layers=set(ContentLayer)
            )
            if isinstance(child, TextItem)
            and child.prov
            and clean_text(child.text)
            and child.self_ref not in caption_refs
        ]
        if cls in DATA_FIGURE_CLASSES and share >= MIN_FIGURE_AREA:
            captions = [ref.resolve(self.doc).text for ref in picture.captions]
            self.result.figures.append(
                {
                    "doc_id": self.doc_id,
                    "figure_id": picture.self_ref,
                    "class": cls,
                    "confidence": confidence,
                    **position(self.doc, picture),
                    "area_share": round(share, 4),
                    "caption": " ".join(c for c in captions if c),
                    "n_texts": len(inner),
                }
            )
            self.captions(picture)
            for child in inner:
                self.add(child, "figure_text", child.text, figure_id=picture.self_ref)
        else:
            self.result.dropped[f"picture_{cls}"] += 1
            self.captions(picture)
            if share >= MIN_FIGURE_AREA and cls not in LABEL_PICTURE_CLASSES:
                for child in inner:  # text set on a photo: a KPI callout, a certificate
                    self.add(
                        child,
                        "picture_text",
                        child.text,
                        picture_id=picture.self_ref,
                        picture_class=cls,
                    )
            else:
                self.result.dropped["text_chars_in_dropped_pictures"] += sum(
                    len(child.text) for child in inner
                )
                self.emitted.update(child.self_ref for child in inner)


def clean_document(doc: DoclingDocument, doc_id: str) -> Result:
    """Elements and data figures of one parsed report. An upload calls this directly."""
    return _Cleaner(doc, doc_id).run()


def to_markdown(elements: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    page = None
    for element in elements:
        if element["page"] != page:
            page = element["page"]
            parts.append(f"<!-- page {page} -->")
        parts.append(element["text"])
    return "\n\n".join(parts) + "\n"


class NoTextLayer(ValueError):
    """A report whose pages carry almost no text: a scanned PDF."""


def require_text(elements: list[dict[str, Any]], n_pages: int, doc_id: str) -> None:
    """Raise NoTextLayer for a report with fewer than MIN_TEXT_PER_PAGE characters a page."""
    per_page = sum(len(e.get("text") or "") for e in elements) / max(n_pages, 1)
    if per_page < MIN_TEXT_PER_PAGE:
        raise NoTextLayer(
            f"{doc_id}: {per_page:.0f} characters of text a page; a scanned PDF? Text recognition"
            " (OCR) is off, so it cannot be read"
        )


def write_outputs(result: Result, doc_id: str, out_dir: Path = OUT_DIR) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)

    def jsonl(rows: list[dict[str, Any]]) -> str:
        return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)

    write_atomic(out_dir / f"{doc_id}.jsonl", jsonl(result.elements))
    write_atomic(out_dir / f"{doc_id}.figures.jsonl", jsonl(result.figures))
    write_atomic(out_dir / f"{doc_id}.md", to_markdown(result.elements))


def main(
    argv: list[str] | None = None, docling_dir: Path = DOCLING_DIR, out_dir: Path = OUT_DIR
) -> int:

    def work(doc_id: str) -> None:
        doc = DoclingDocument.load_from_json(docling_dir / f"{doc_id}.json")
        result = clean_document(doc, doc_id)
        require_text(result.elements, len(doc.pages), doc_id)
        write_outputs(result, doc_id, out_dir)
        kept = Counter(element["type"] for element in result.elements)
        print(f"{doc_id}: kept {dict(sorted(kept.items()))}, {len(result.figures)} data figures")
        print(f"{doc_id}: dropped {dict(sorted(result.dropped.items()))}")

    with only_run("clean"):
        return each_document(select_docs(argv), work)


if __name__ == "__main__":
    sys.exit(main())
