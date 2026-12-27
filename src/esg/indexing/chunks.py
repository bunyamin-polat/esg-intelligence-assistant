"""Split a report's clean elements into chunks for retrieval, in one of three ways (E5):

- element: each paragraph, list item, footnote or table is a chunk, under its section path.
  Elements shorter than MIN_WORDS (chart labels, a number and its caption) join the elements
  after them in the same section on the same page.
- fixed: the report's text in reading order, cut into windows of `size` words that overlap by
  `overlap` words, with no regard for sections or tables. The classic baseline.
- section: the elements of a section together, under its section path, up to `size` words;
  a longer section is split between elements.

Tables are never split: in "element" and "section" a table is a chunk of its own, written in one
of three ways (`tables`):

- markdown: the table as the parser wrote it, a grid of cells
- sentences: one line per data row with its group row and column headers,
  "GHG Emissions (MT CO2e) › Scope 1: FY25 12,952; FY24 11,896", so a row reads like text
- rows: the same lines, one chunk per row, boxed on that row's cells

Every chunk keeps the pages, element ids and boxes of the elements it holds, so an answer can
cite its source and the app can highlight it. 380 words are about 512 tokens of English text.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from esg.extraction import charts
from esg.extraction.pdf_tables import carry_headers, readable
from esg.extraction.schema import Dimension, load_schema
from esg.extraction.tables import Grid, layout, unit_candidates

STRATEGIES = ("element", "fixed", "section")
TABLES = ("markdown", "sentences", "rows")
MIN_WORDS = 30
SIZE = 380
OVERLAP = 50
TITLE_WORDS = 25  # a table's title; a longer text above it is a paragraph

Box = tuple[int, tuple[float, ...]]  # page, [left, top, right, bottom] in PDF points


@dataclass(frozen=True)
class Chunk:
    chunk_id: str  # <doc_id>:<strategy>:<n>
    doc_id: str
    strategy: str
    text: str  # what is indexed and what the LLM reads
    pages: tuple[int, ...]
    element_ids: tuple[str, ...]
    boxes: tuple[Box, ...]
    row: int | None = None  # the table row of a row chunk


def boxes_of(element: dict[str, Any]) -> list[Box]:
    boxes = element.get("boxes") or [{"page": element["page"], "bbox": element["bbox"]}]
    return [(b["page"], tuple(b["bbox"])) for b in boxes]


def section_of(element: dict[str, Any]) -> str:
    return " › ".join(element.get("section_path") or [])


def n_words(text: str) -> int:
    return len(text.split())


def make_chunk(
    doc_id: str,
    strategy: str,
    n: int,
    text: str,
    elements: list[dict],
    boxes: tuple[Box, ...] = (),
    row: int | None = None,
) -> Chunk:
    ids = tuple(dict.fromkeys(e["element_id"] for e in elements))
    boxes = boxes or tuple(dict.fromkeys(b for e in elements for b in boxes_of(e)))
    pages = tuple(sorted({page for page, _ in boxes}))
    return Chunk(f"{doc_id}:{strategy}:{n}", doc_id, strategy, text, pages, ids, boxes, row)


def table_sentences(
    table: dict[str, Any], pdf_path: Path | None = None
) -> list[tuple[int, str, tuple[Box, ...]]]:
    """(row, line, boxes of the row's cells) for every data row of a table. The header is the
    row that names the years, or the first row; a row with a label and no values is a group
    row, whose label goes before the rows under it. With `pdf_path`, a table whose parsed
    cells name no years is first rebuilt from the PDF's words, as for the KPIs (E4)."""
    found = readable(table, pdf_path) if pdf_path else None
    if found is not None:
        table, grid, lay = found
    else:
        grid = Grid.from_table(table)
        lay = layout(grid)
    if not grid.rows:
        return []
    header = lay.header_row if lay else grid.rows[0]
    titles = {col: grid.text(header, col) for col in range(grid.n_cols)}
    out, group = [], ""
    for row in grid.rows:
        if row <= header:
            continue
        by_cell = {}  # a spanning cell fills several columns: keep it once, at its first column
        for col in range(grid.n_cols):
            cell = grid.cell(row, col)
            if cell is not None and id(cell) not in by_cell:
                by_cell[id(cell)] = (col, cell)
        cells = list(by_cell.values())
        label = grid.text(row, 0)
        values = [(col, c["text"].strip()) for col, c in cells if col > 0 and c["text"].strip()]
        if not values:
            group = label or group
            continue
        line = "; ".join(f"{titles[col]} {text}".strip() for col, text in values)
        head = " › ".join(x for x in (group, label) if x)
        boxes = tuple((table["page"], tuple(c["bbox"])) for _, c in cells if c.get("bbox"))
        out.append((row, f"{head}: {line}" if head else line, boxes))
    return out


@cache
def dimensions() -> tuple[Dimension, ...]:
    return tuple(load_schema().dimensions.values())


def unit_above(table: dict[str, Any]) -> str:
    """The title above a table when it writes the unit of its values ("GHG emissions (tCO2e)"),
    which the rows then lack; "" when it is the section's own, already in the chunk."""
    for text in reversed(table.get("above", [])):
        if n_words(text) > TITLE_WORDS or text in (table.get("section_path") or []):
            continue
        if any(d.factor(u) is not None for u in unit_candidates(text) for d in dimensions()):
            return text
    return ""


def grouped(
    groups: Iterable[list[dict]],
    doc_id: str,
    strategy: str,
    tables: str = "markdown",
    pdf_path: Path | None = None,
) -> list[Chunk]:
    """One chunk per group of elements (their section path, then their texts); a table as
    `tables` says."""
    chunks: list[Chunk] = []
    for group in groups:
        path = section_of(group[0])
        is_table = group[0]["type"] == "table" and tables != "markdown"
        lines = table_sentences(group[0], pdf_path) if is_table else []
        if lines and (title := unit_above(group[0])):
            path = f"{path}\n{title}" if path else title
        parts: list[tuple[str, tuple[Box, ...], int | None]]  # body, boxes, table row
        if tables == "rows" and lines:
            parts = [(line, boxes, row) for row, line, boxes in lines]
        elif lines:
            parts = [("\n".join(line for _, line, _ in lines), (), None)]
        else:
            parts = [("\n".join(e["text"] for e in group), (), None)]
        for body, boxes, row in parts:
            text = f"{path}\n{body}" if path else body
            chunks.append(make_chunk(doc_id, strategy, len(chunks), text, group, boxes, row))
    return chunks


def element_groups(elements: list[dict]) -> Iterable[list[dict]]:
    buffer: list[dict] = []
    for e in elements:
        if buffer and (
            e["type"] == "table"
            or section_of(e) != section_of(buffer[0])
            or e["page"] != buffer[0]["page"]
        ):
            yield buffer
            buffer = []
        if e["type"] == "table":
            yield [e]
            continue
        buffer.append(e)
        if sum(n_words(x["text"]) for x in buffer) >= MIN_WORDS:
            yield buffer
            buffer = []
    if buffer:
        yield buffer


def section_groups(elements: list[dict], size: int) -> Iterable[list[dict]]:
    buffer: list[dict] = []
    for e in elements:
        too_long = sum(n_words(x["text"]) for x in buffer) + n_words(e["text"]) > size
        if buffer and (e["type"] == "table" or section_of(e) != section_of(buffer[0]) or too_long):
            yield buffer
            buffer = []
        if e["type"] == "table":
            yield [e]
        else:
            buffer.append(e)
    if buffer:
        yield buffer


def fixed_chunks(elements: list[dict], doc_id: str, size: int, overlap: int) -> list[Chunk]:
    """Windows over the words of the whole report; headings are plain text here."""
    stream: list[tuple[str, int]] = []  # word, index of its element
    for i, e in enumerate(elements):
        stream.extend((word, i) for word in e["text"].lstrip("#").split())
    chunks = []
    for start in range(0, len(stream), size - overlap):
        window = stream[start : start + size]
        members = [elements[i] for i in dict.fromkeys(i for _, i in window)]
        text = " ".join(word for word, _ in window)
        chunks.append(make_chunk(doc_id, "fixed", len(chunks), text, members))
        if start + size >= len(stream):
            break
    return chunks


def chunk_elements(
    elements: list[dict],
    strategy: str,
    size: int = SIZE,
    overlap: int = OVERLAP,
    tables: str = "markdown",
    pdf_path: Path | None = None,
) -> list[Chunk]:
    """The chunks of one report's clean elements (in reading order) for a strategy. `tables`
    applies to "element" and "section"; "fixed" cuts the text as written. `pdf_path` lets
    broken tables be rebuilt from the PDF when they are written as sentences or rows."""
    if strategy not in STRATEGIES:
        raise ValueError(f"unknown chunking strategy {strategy!r}")
    if tables not in TABLES:
        raise ValueError(f"unknown table form {tables!r}")
    if not elements:
        return []
    doc_id = elements[0]["doc_id"]
    if strategy == "fixed":
        return fixed_chunks(elements, doc_id, size, overlap)
    if pdf_path is not None:
        elements = charts.in_place(carry_headers(elements, pdf_path), pdf_path)
    content = [e for e in elements if e["type"] != "section_header" and e["text"].strip()]
    if strategy == "element":
        return grouped(element_groups(content), doc_id, strategy, tables, pdf_path)
    return grouped(section_groups(content, size), doc_id, strategy, tables, pdf_path)


def within_budget(ranking: Sequence[Chunk], budget: int) -> list[Chunk]:
    """The top chunks whose words fit the budget; the first chunk always counts."""
    used: list[Chunk] = []
    words = 0
    for c in ranking:
        n = len(c.text.split())
        if used and words + n > budget:
            break
        used.append(c)
        words += n
    return used
