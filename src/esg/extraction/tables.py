"""Read a clean table the way the KPI mappers need it.

A `Grid` holds the cells by their original row and column (a spanning cell fills every slot it
covers). `layout()` finds the header row whose cells are years ("FY25", "FY2025", "2025", and
"CY22" for a calendar year) and an optional "Unit" column. A prefixed year may carry a footnote
mark, glued or apart ("FY244" is FY24 with note 4, "FY25 4,5", "FY25⁵"); a bare year may not, so a
value cell such as "2025 1" is never taken for a header. Only in a row that two plain years already
head does "2021 52" read as the year that goes on in their order (AMD FY2021).

`find_unit()` looks for the unit of a row where reports put it: a Unit column (Alphabet),
parentheses in the row label ("Renewable electricity percentage (%)"), in a group row above
("GHG Emissions (MT CO2e)", NVIDIA) or in the header row's label ("Energy (MWh)"). `row_unit()`
also takes one written above the table. Only units the metric's dimension knows are accepted, so
a word in parentheses is never taken for a unit.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from esg.extraction.schema import SCALE_OF, Dimension, label_key, unit_key
from esg.extraction.values import parse_value

FOOTNOTE = r"(?:\s*[\d⁰¹²³⁴⁵⁶⁷⁸⁹][\d⁰¹²³⁴⁵⁶⁷⁸⁹,]{0,4})?"
FISCAL_YEAR = re.compile(rf"(20\d{{2}})|[FC]Y\s?'?(20\d{{2}}|\d{{2}}){FOOTNOTE}", re.IGNORECASE)
NOTED_YEAR = re.compile(r"(20\d{2})\s+\d{1,3}(?:\s*,\s*\d{1,3})*")
UNIT_HEADER = re.compile(r"units?\s*[\d⁰¹²³⁴⁵⁶⁷⁸⁹,]*", re.IGNORECASE)
PARENS = re.compile(r"\(([^()]*)\)")
BRACKETS = re.compile(r"\[([^\[\]]*)\]")  # "(metric tons of CO2 equivalent [MTCO2e])"
NOTE = re.compile(r"\s*\(([^()]*)\)\s*$")  # "2019 (Baseline)": a note on the year's column
PLANNED = re.compile(r"target|goal|aim|ambition|commitment|plan", re.IGNORECASE)


def year_of(text: str) -> int | None:
    """The fiscal (or calendar) year a header cell names, or None. A note in parentheses after
    the year leaves it the year ("2019 (Baseline)"), unless it makes the column a plan
    ("2030 (target)")."""
    text = text.strip()
    note = NOTE.search(text)
    if note and not PLANNED.search(note[1]):
        text = text[: note.start()]
    match = FISCAL_YEAR.fullmatch(text.strip())
    if not match:
        return None
    year = match[1] or match[2]
    return int(year) if len(year) == 4 else 2000 + int(year)


@dataclass(frozen=True)
class Grid:
    cells: dict[tuple[int, int], dict[str, Any]]
    rows: tuple[int, ...]  # original row numbers, rows dropped by the clean stage left out
    n_cols: int

    @classmethod
    def from_table(cls, table: dict[str, Any]) -> Grid:
        cells: dict[tuple[int, int], dict[str, Any]] = {}
        for cell in table["cells"]:
            for row in range(cell["row"], cell["row"] + cell.get("row_span", 1)):
                for col in range(cell["col"], cell["col"] + cell.get("col_span", 1)):
                    cells[(row, col)] = cell
        rows = tuple(sorted({row for row, _ in cells}))
        n_cols = 1 + max((col for _, col in cells), default=-1)
        return cls(cells, rows, n_cols)

    def cell(self, row: int, col: int) -> dict[str, Any] | None:
        return self.cells.get((row, col))

    def text(self, row: int, col: int) -> str:
        cell = self.cells.get((row, col))
        return cell["text"].strip() if cell else ""


@dataclass(frozen=True)
class Layout:
    header_row: int
    years: dict[int, int]  # column -> fiscal year
    unit_col: int | None


def row_years(grid: Grid, row: int) -> tuple[dict[int, int], bool]:
    """The year columns a row names, each year once (a header cell spanning columns names it in
    each), and whether it names a year again in another cell (column groups)."""
    years: dict[int, int] = {}
    noted: dict[int, int] = {}  # "2021 52": a year with a note, or a value with one
    cells: dict[int, int] = {}  # year -> the cell that names it
    grouped = False
    for col in range(grid.n_cols):
        year = year_of(grid.text(row, col))
        if year is None:
            if match := NOTED_YEAR.fullmatch(grid.text(row, col)):
                noted[col] = int(match[1])
            continue
        cell = id(grid.cell(row, col))
        if year not in years.values():
            years[col], cells[year] = year, cell
        elif cells[year] != cell:
            grouped = True
    if len(years) >= 2:  # beside plain years, one that goes on in their order is a year too
        for col, year in noted.items():
            line = dict(sorted((years | {col: year}).items()))
            found = list(line.values())
            in_order = found in (sorted(set(found)), sorted(set(found), reverse=True))
            years = line if in_order else years
    return years, grouped


def heads(grid: Grid, row: int) -> Layout | None:
    """The row as a year header: at least two different years in order (rising or falling, as a
    time axis does) and none named twice. Years out of order are a sentence the PDF fallback
    read as a line ("by CY30 from the CY20 baseline"); a year named in two cells heads column
    groups ("Hazardous: 2022 2023 | Total: 2022 2023"), where which group a row's value belongs
    to is not known."""
    years, grouped = row_years(grid, row)
    found = list(years.values())
    if grouped or len(found) < 2 or found not in (sorted(found), sorted(found, reverse=True)):
        return None
    unit_col = next(
        (c for c in range(grid.n_cols) if UNIT_HEADER.fullmatch(grid.text(row, c).strip())), None
    )
    return Layout(row, years, unit_col)


def layout(grid: Grid) -> Layout | None:
    """The table's first year header, or None when no row heads it (see `heads`)."""
    return next((lay for row in grid.rows if (lay := heads(grid, row)) is not None), None)


def sections(grid: Grid, lay: Layout) -> list[tuple[int, Layout | None]]:
    """The headers a table's rows read by, from `lay` down. A table may start a section with a
    header of its own ("Water · Unit · 2021 · 2022 · · 2023" under an energy section) whose
    columns differ; its rows read by that header. A row that names two different years but heads
    no section (column groups, years out of order) ends what can be read: None."""
    out: list[tuple[int, Layout | None]] = [(lay.header_row, lay)]
    for row in grid.rows:
        if row <= lay.header_row:
            continue
        years, _ = row_years(grid, row)
        if len(set(years.values())) >= 2:
            out.append((row, heads(grid, row)))
    return out


def header_of(found: list[tuple[int, Layout | None]], row: int) -> Layout | None:
    """The header `row` reads by: the nearest section header above it (None: not readable)."""
    return next((lay for header, lay in reversed(found) if header < row), None)


def unit_text(grid: Grid, lay: Layout, row: int) -> str:
    """A row's Unit cell, joined with the cells after it up to the first year column: a parser
    can split one unit over two columns ("Metric | tons", Alphabet). A cell with a number is no
    part of it."""
    if lay.unit_col is None:
        return ""
    first_year = min((c for c in lay.years if c > lay.unit_col), default=grid.n_cols)
    parts: list[str] = []
    seen: set[int] = set()
    for col in range(lay.unit_col, first_year):
        cell, text = grid.cell(row, col), grid.text(row, col)
        if not text or id(cell) in seen or parse_value(text) is not None:
            continue
        seen.add(id(cell))
        parts.append(text)
    return " ".join(parts)


def is_group_row(grid: Grid, lay: Layout, row: int) -> bool:
    """A row with a label but no value under any year: a heading inside the table."""
    has_label = bool(grid.text(row, 0))
    has_value = any(parse_value(grid.text(row, col)) for col in lay.years)
    return has_label and not has_value


def group_rows_above(grid: Grid, lay: Layout, row: int) -> list[str]:
    """Labels of the group rows between the header and `row`, nearest first, then the header
    row's own label, which heads the whole table ("Energy (MWh)", NVIDIA FY23)."""
    above = [r for r in grid.rows if lay.header_row < r < row]
    groups = [grid.text(r, 0) for r in reversed(above) if is_group_row(grid, lay, r)]
    title = grid.text(lay.header_row, 0)
    return [*groups, title] if title else groups


def label_col(grid: Grid, lay: Layout, row: int, quoted: str) -> int | None:
    """The column that holds the label an LLM quotes for a row, of those before the units and
    years: the first in most tables, the next one where the first names a group of rows
    (Qualcomm's "GHG Emissions | Total Scope 1 ..."). None when no such cell says it."""
    end = min([*lay.years, *([] if lay.unit_col is None else [lay.unit_col])])
    texts = {col: grid.text(row, col) for col in range(max(end, 1))}
    agree = [col for col, text in texts.items() if labels_agree(quoted, text)]
    exact = [col for col in agree if label_key(quoted) == label_key(texts[col])]
    return next(iter(exact or agree), None)


def groups_of(grid: Grid, lay: Layout, row: int, col: int) -> list[str]:
    """What a row whose label stands in column `col` belongs to, nearest first: the last name in
    each column before it, then the group rows above."""
    rows = [r for r in reversed(grid.rows) if lay.header_row < r <= row]
    left = [next((t for r in rows if (t := grid.text(r, c))), "") for c in reversed(range(col))]
    return [*filter(None, left), *group_rows_above(grid, lay, row)]


def unit_candidates(text: str) -> list[str]:
    """Each part of `text` in parentheses or brackets and its word suffixes, longest first:
    "(Scope 1 and 2 mtCO2e/$M revenue)" -> ..., "mtCO2e/$M revenue", "revenue". A suffix never
    leaves out a scale word: "(billions of gallons)" gives no "gallons", which would make the
    value a billion times too small; the whole is read as billion gallons or not at all."""
    out = []
    for part in [*PARENS.findall(text), *BRACKETS.findall(text)]:
        words = BRACKETS.sub(" ", part).split()
        for i in range(len(words)):
            out.append(" ".join(words[i:]))
            if SCALE_OF.fullmatch(words[i]):
                break
    return out


def find_unit(dimension: Dimension, unit_cell: str, label: str, groups: list[str]) -> str | None:
    """The first unit of `dimension` found in the Unit column, the row label or a group row."""
    candidates = [unit_cell, *unit_candidates(label)]
    candidates += [c for group in groups for c in unit_candidates(group)]
    for candidate in candidates:
        if candidate and dimension.factor(candidate) is not None:
            return candidate
    return "" if dimension.factor("") is not None else None  # a ratio such as PUE has none


def row_unit(
    dimension: Dimension,
    percent: bool,
    unit_cell: str,
    label: str,
    groups: list[str],
    hint: str | None = None,
    around: Sequence[str] = (),
) -> str | None:
    """The unit of a value: "%" when the cell says so, else what `find_unit` finds in the
    table, else `hint` (a unit an LLM read), if the dimension knows it and the row, its Unit
    cell, a group row above or the text `around` the table really writes it, else what that text
    has in parentheses ("Energy use by type (MWh)"). A row with a Unit cell of its own takes no
    unit from around the table. A unit that is not written is no unit."""
    if percent and dimension.factor("%") is not None:
        return "%"
    unit = find_unit(dimension, unit_cell, label, groups)
    outside = [] if unit_cell else list(around)
    written = unit_key(" ".join([unit_cell, label, *groups, *outside]))
    known = bool(hint) and dimension.factor(hint) is not None
    if unit is None and known and unit_key(hint) and unit_key(hint) in written:
        return hint
    return find_unit(dimension, "", "", outside) if unit is None else unit


def labels_agree(quoted: str, label: str) -> bool:
    """Whether a label an LLM quotes is the row's label (one may contain the other, as in
    "Category 1: ... › GHGP-aligned" for the row "GHGP-aligned")."""
    a, b = label_key(quoted), label_key(label)
    return bool(a and b) and (a in b or b in a)
