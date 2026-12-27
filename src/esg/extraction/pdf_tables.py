"""Rebuild a table from the PDF's own words when the parser lost its structure (experiment E4).

Docling sometimes merges a table's rows: on NVIDIA p. 32 the header and two value rows end up
in one cell, so no row names the years and `tables.layout` finds nothing. The PDF still draws
every word at its place. `rebuild()` reads the words inside the table's box, groups them into
lines by their height on the page, takes the columns from the line that names the years and
puts each number under the nearest year column; the words left of the first year column form
the row label. A piece of a table the parser cut up (AMD's data pages) has no such line
inside its box: then the nearest line above it, within its width, heads it, if that line names
one year per value column and a row has numbers under two of them. The lines between that header
and the piece are rows of the same table the parser left out (AMD's total energy use), so they
are read with it.

`carry_headers()` heads a table that goes on from the page before, where the report writes the
years only once (AMD FY2021's environmental data, four pages long). It also gives each table the
text that stands right above it on the page, `above`: a report can write there what the table does
not say itself, such as its unit ("Energy use by type (MWh)", Texas Instruments).

A footnote marker set in a smaller font right after a number ("12,952¹") stays apart from it
("12,952 1"), so it is not read as digits of the value.

The result is a table record in the clean stage's format (cells with row, column, text and a
box), marked `source: pdf_words`, so every mapper reads it like any other table and the app
can highlight its cells.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium

from esg.extraction.tables import Grid, Layout, layout, row_years, year_of
from esg.extraction.values import parse_value
from esg.pdf_lock import PDFIUM

SUPERSCRIPT = 0.8  # a character this much smaller than the one before starts a new word
RAISED = 0.7  # a digit whose ink is this much shorter than the digits before it, set higher


@dataclass
class Word:
    text: str
    left: float  # PDF points, top-left origin
    top: float
    right: float
    bottom: float
    size: float

    @property
    def center(self) -> float:
        return (self.left + self.right) / 2


@dataclass(frozen=True)
class Char:
    text: str
    loose: tuple[float, float, float, float]  # left, top, right, bottom; top-left origin
    glyph_height: float  # the tight box: the ink of the character
    glyph_bottom: float  # PDF points from the page's foot: a raised character sits higher


@lru_cache(maxsize=32)
def page_chars(pdf_path: Path, page_no: int) -> tuple[Char, ...]:
    """Every character of a 1-based page with its boxes, read once per page."""
    with PDFIUM:
        pdf = pdfium.PdfDocument(pdf_path)
        try:
            page = pdf[page_no - 1]
            height = page.get_height()
            textpage = page.get_textpage()
            out = []
            for i in range(textpage.count_chars()):
                x0, y0, x1, y1 = textpage.get_charbox(i, loose=True)
                _, t0, _, t1 = textpage.get_charbox(i, loose=False)
                out.append(Char(textpage.get_text_range(i, 1), (x0, height - y1, x1, height - y0),
                                t1 - t0, t0))  # fmt: skip
            return tuple(out)
        finally:
            pdf.close()


def words_in(pdf_path: Path, page_no: int, bbox: list[float]) -> list[Word]:
    """Words whose characters lie inside `bbox` (top-left origin) on a 1-based page. A footnote
    mark stays apart from the number before it, whether it is set in a smaller font or drawn
    smaller and raised at the same font size ("3.31¹" -> "3.31", "1")."""
    left, top, right, bottom = bbox
    words: list[Word] = []
    current: Word | None = None
    digit_height = baseline = 0.0  # of the current word's digits
    for c in page_chars(pdf_path, page_no):
        # The loose box spans the font's ascent to descent, so its height measures the font
        # size even where the PDF scales text by a matrix (the reported size is 1).
        x0, ct, x1, cb = c.loose
        inside = left <= (x0 + x1) / 2 <= right and top <= (ct + cb) / 2 <= bottom
        if not c.text.strip() or x1 <= x0 or not inside:
            current = None
            continue
        size = cb - ct
        raised = (  # a digit drawn smaller and higher than the digits before it
            c.text.isdigit()
            and digit_height > 0
            and c.glyph_height < RAISED * digit_height
            and c.glyph_bottom - baseline > 0.25 * digit_height
        )
        new_word = (
            current is None
            or x0 - current.right > 0.2 * size  # a gap
            or abs((ct + cb) / 2 - (current.top + current.bottom) / 2) > 0.6 * current.size
            or size < SUPERSCRIPT * current.size  # a superscript after normal text
            or current.size < SUPERSCRIPT * size  # normal text after a superscript
            or raised
        )
        if new_word:
            current = Word(c.text, x0, ct, x1, cb, size)
            words.append(current)
            digit_height = baseline = 0.0
        else:
            current.text += c.text
            current.right, current.top = max(current.right, x1), min(current.top, ct)
            current.bottom = max(current.bottom, cb)
        if c.text.isdigit() and (digit_height == 0 or c.glyph_height >= RAISED * digit_height):
            digit_height = max(digit_height, c.glyph_height)
            baseline = c.glyph_bottom if baseline == 0 else min(baseline, c.glyph_bottom)
    return words


def cell_text(pdf_path: Path, page_no: int, bbox: list[float]) -> str:
    """A table cell's text as the PDF sets it: its words in reading order, a footnote mark apart
    from its number ("3.31 1")."""
    left, top, right, bottom = bbox
    lines = lines_of(words_in(pdf_path, page_no, [left - 1, top - 1, right + 1, bottom + 1]))
    return " ".join(w.text for line in lines for w in line)


def lines_of(words: list[Word]) -> list[list[Word]]:
    """Words grouped into lines: a word joins a line its vertical span overlaps."""
    lines: list[tuple[float, float, list[Word]]] = []
    for word in sorted(words, key=lambda w: w.top):
        for i, (top, bottom, members) in enumerate(lines):
            overlap = min(bottom, word.bottom) - max(top, word.top)
            if overlap > 0.3 * min(bottom - top, word.bottom - word.top):
                members.append(word)
                lines[i] = (min(top, word.top), max(bottom, word.bottom), members)
                break
        else:
            lines.append((word.top, word.bottom, [word]))
    return [sorted(members, key=lambda w: w.left) for _, _, members in lines]


def box(words: list[Word]) -> list[float]:
    return [
        round(min(w.left for w in words), 1),
        round(min(w.top for w in words), 1),
        round(max(w.right for w in words), 1),
        round(max(w.bottom for w in words), 1),
    ]


def header_above(table: dict[str, Any], pdf_path: Path) -> list[Word] | None:
    """The nearest line above the table, on its page and within its width, that names two
    years: the header of a table the parser cut into pieces, of which this is a later one
    (AMD's data pages: one "Year-end 2022 2023 2024" line over several pieces)."""
    left, top, right, _ = table["bbox"]
    lines = lines_of(words_in(pdf_path, table["page"], [left, 0, right, top]))
    named = [line for line in lines if len(years_in(line)) >= 2]
    return named[-1] if named else None


def lines_between(table: dict[str, Any], header: list[Word], pdf_path: Path) -> list[list[Word]]:
    """The lines from under a header line down to the table, within the table's width."""
    left, top, right, _ = table["bbox"]
    below = max(w.bottom for w in header)
    if below >= top:
        return []
    return lines_of(words_in(pdf_path, table["page"], [left, below, right, top]))


def rebuild(table: dict[str, Any], pdf_path: Path) -> dict[str, Any] | None:
    """The table rebuilt from the PDF's words, or None when neither a line inside it nor the
    nearest line above it names two years, or when no row has numbers under two of them."""
    lines = lines_of(words_in(pdf_path, table["page"], table["bbox"]))
    left_out = 0  # rows above the piece, which the parser did not take for its table
    header = next((i for i, line in enumerate(lines) if len(years_in(line)) >= 2), None)
    if header is not None and repeats_a_year(lines[header]):
        return None  # column groups, as `tables.layout` says
    if header is not None:
        header_line, body = lines[header], lines[header + 1 :]
    else:
        above = header_above(table, pdf_path)
        # a line above heads these rows only if it names a year for each of their value columns
        if (
            above is None
            or repeats_a_year(above)
            or len(years_in(above)) != Grid.from_table(table).n_cols - 1
        ):
            return None
        between = lines_between(table, above, pdf_path)
        header_line, body, left_out = above, between + lines, len(between)
    columns = years_in(header_line)  # (x center, word) per year, left to right
    centers = [x for x, _ in columns]
    half = min(b - a for a, b in zip(centers, centers[1:], strict=False)) / 2
    first_left = centers[0] - half
    cells = [{"row": 0, "col": c + 1, "text": w.text, "bbox": box([w])} for c, (_, w) in
             enumerate(columns)]  # fmt: skip
    label_words = [w for w in header_line if w.right <= first_left]
    if label_words:
        cells.append({"row": 0, "col": 0, "text": " ".join(w.text for w in label_words),
                      "bbox": box(label_words)})  # fmt: skip
    numbered_rows = 0  # rows with a number under at least two year columns
    for row, line in enumerate(body, start=1):
        label = [w for w in line if w.right <= first_left]
        if label:
            cells.append({"row": row, "col": 0, "text": " ".join(w.text for w in label),
                          "bbox": box(label)})  # fmt: skip
        numbers = 0
        for c, center in enumerate(centers):
            in_column = [w for w in line if abs(w.center - center) <= half and w not in label]
            if in_column:
                text = " ".join(w.text for w in in_column)
                numbers += parse_value(text) is not None
                cells.append({"row": row, "col": c + 1, "text": text,
                              "bbox": box(in_column)})  # fmt: skip
        numbered_rows += numbers >= 2 and row > left_out
    if header is None and not numbered_rows:  # a line above that is no header of these rows
        return None
    return {
        **{k: table[k] for k in ("doc_id", "element_id", "page", "section_path") if k in table},
        "type": "table",
        "bbox": table["bbox"],
        "source": "pdf_words",
        "cells": cells,
    }


def repeats_a_year(line: list[Word]) -> bool:
    """Whether a line names a year twice: the header of column groups."""
    years = [year_of(word.text) for word in line]
    named = [y for y in years if y is not None]
    return len(named) != len(set(named))


def years_in(line: list[Word]) -> list[tuple[float, Word]]:
    """The words of a line that name years, once per year, as (x center, word)."""
    seen: set[int] = set()
    out = []
    for word in line:
        year = year_of(word.text)
        if year is not None and year not in seen:
            seen.add(year)
            out.append((word.center, word))
    return out


def readable(
    table: dict[str, Any], pdf_path: Path | None
) -> tuple[dict[str, Any], Grid, Layout] | None:
    """The table with its grid and year layout; rebuilt from the PDF's words when the parsed
    table names no years and a PDF is given. None when neither works."""
    grid = Grid.from_table(table)
    lay = layout(grid)
    if lay is not None:
        return table, grid, lay
    if pdf_path is None or not table.get("bbox"):
        return None
    rebuilt = rebuild(table, pdf_path)
    if rebuilt is None:
        return None
    rebuilt |= {"above": table["above"]} if "above" in table else {}
    grid = Grid.from_table(rebuilt)
    lay = layout(grid)
    return (rebuilt, grid, lay) if lay is not None else None


ABOVE = ("text", "section_header", "caption")
MAX_ABOVE = 2  # a title and the line or paragraph under it


def text_above(page: Sequence[dict[str, Any]], box: Sequence[float]) -> list[str]:
    """What stands right above a table or chart, over its width and nearest last: up to two
    texts, none beyond another table."""
    left, top, right, _ = box
    over = [
        e for e in page
        if e.get("bbox") and e["bbox"][3] <= top + 2
        and e["bbox"][0] < right and e["bbox"][2] > left
    ]  # fmt: skip
    out: list[str] = []
    for e in sorted(over, key=lambda e: e["bbox"][3], reverse=True):
        if e["type"] == "table" or len(out) == MAX_ABOVE:
            break
        if e["type"] in ABOVE:
            out.append(e["text"].lstrip("# ").strip())
    return out[::-1]


def center(cell: dict[str, Any] | None) -> float | None:
    return (cell["bbox"][0] + cell["bbox"][2]) / 2 if cell and cell.get("bbox") else None


def goes_on(table: dict[str, Any], before: dict[str, Any], grid: Grid, lay: Layout) -> bool:
    """Whether `table` is the rest of `before`, the last table of the page before it: the same
    section and number of columns, each value nearest to the year its column has there, and a row
    with numbers under two of them. A table that names a year itself has its own header."""
    here = Grid.from_table(table)
    if (
        table["page"] != before["page"] + 1
        or here.n_cols != grid.n_cols
        or (table.get("section_path") or [])[-1:] != (before.get("section_path") or [])[-1:]
        or any(row_years(here, row)[0] for row in here.rows)
    ):
        return False
    heads = {col: center(grid.cell(lay.header_row, col)) for col in lay.years}
    if any(x is None for x in heads.values()):
        return False
    places = sorted(heads.values())
    width = min((b - a for a, b in zip(places, places[1:], strict=False)), default=0.0)
    numbered = 0
    for row in here.rows:
        cells = {col: here.cell(row, col) for col in lay.years}
        values = {c: cell for c, cell in cells.items() if cell and parse_value(cell["text"])}
        for col, cell in values.items():
            x = center(cell)
            if x is None or abs(x - heads[col]) > width / 2:  # nearer to another year
                return False
        numbered += len(values) >= 2
    return numbered > 0


def carry_headers(
    elements: Sequence[dict[str, Any]], pdf_path: Path | None
) -> list[dict[str, Any]]:
    """The elements, each table with the text above it (`text_above`), and one that goes on from
    the page before with the year header it leaves out, as a row above its first (row -1 when that
    is 0)."""
    out: list[dict[str, Any]] = []
    pages: dict[int, list[dict[str, Any]]] = {}
    for element in elements:
        pages.setdefault(element["page"], []).append(element)
    before: tuple[dict[str, Any], Grid, Layout] | None = None  # the last table, if it is readable
    for element in elements:
        if element["type"] != "table":
            out.append(element)
            continue
        if element.get("bbox") and (above := text_above(pages[element["page"]], element["bbox"])):
            element = element | {"above": above}
        found = readable(element, pdf_path)
        if found is None and before is not None and goes_on(element, *before):
            _, grid, lay = before
            first = min(c["row"] for c in element["cells"]) - 1
            header = [grid.cell(lay.header_row, col) for col in range(grid.n_cols)]
            cells = [c | {"row": first, "row_span": 1} for c in unique(header)]
            element = element | {"cells": cells + element["cells"]}
            found = readable(element, pdf_path)
        before = found
        out.append(element)
    return out


def unique(cells: Sequence[dict[str, Any] | None]) -> list[dict[str, Any]]:
    """The cells once each: a spanning cell stands under several columns."""
    return list({id(c): c for c in cells if c is not None}.values())
