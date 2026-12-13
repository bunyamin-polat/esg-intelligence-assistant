"""Read a clean table the way the KPI mappers need it.

A `Grid` holds the cells by their original row and column (a spanning cell fills every slot it
covers). `layout()` finds the header row whose cells are years ("FY25", "FY2025", "2025", and
"CY22" for a calendar year) and an optional "Unit" column. A prefixed year may carry a footnote
mark, glued or apart ("FY244" is FY24 with note 4, "FY25 4,5", "FY25⁵"); a bare year may not, so a
value cell such as "2025 1" is never taken for a header.

`find_unit()` looks for the unit of a row where reports put it: a Unit column (Alphabet),
parentheses in the row label ("Renewable electricity percentage (%)"), in a group row above
("GHG Emissions (MT CO2e)", NVIDIA) or in the header row's label ("Energy (MWh)"). Only units
the metric's dimension knows are accepted, so a word in parentheses is never taken for a unit.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from esg.extraction.schema import SCALE_OF, Dimension, label_key, unit_key
from esg.extraction.values import parse_value

FOOTNOTE = r"(?:\s*[\d⁰¹²³⁴⁵⁶⁷⁸⁹][\d⁰¹²³⁴⁵⁶⁷⁸⁹,]{0,4})?"
FISCAL_YEAR = re.compile(rf"(20\d{{2}})|[FC]Y\s?'?(20\d{{2}}|\d{{2}}){FOOTNOTE}", re.IGNORECASE)
UNIT_HEADER = re.compile(r"units?\s*[\d⁰¹²³⁴⁵⁶⁷⁸⁹,]*", re.IGNORECASE)
PARENS = re.compile(r"\(([^()]*)\)")


def year_of(text: str) -> int | None:
    """The fiscal (or calendar) year a header cell names, or None."""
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


def layout(grid: Grid) -> Layout | None:
    """The first row that names at least two different years in order (rising or falling, as a
    time axis does), with its year columns. Years out of order are a sentence the PDF fallback
    read as a line ("by CY30 from the CY20 baseline"), not a header. A row that names a year in
    two cells heads column groups ("Hazardous: 2022 2023 | Total: 2022 2023"): which group a
    row's value belongs to is not known, so it is no header and the table is not read."""
    for row in grid.rows:
        years: dict[int, int] = {}
        cells: dict[int, int] = {}  # year -> the header cell that names it
        grouped = False
        for col in range(grid.n_cols):
            year = year_of(grid.text(row, col))
            if year is None:
                continue
            cell = id(grid.cell(row, col))
            if year not in years.values():
                years[col], cells[year] = year, cell
            elif cells[year] != cell:  # not one cell spanning columns: the year again
                grouped = True
        found = list(years.values())
        if grouped:
            continue
        if len(found) >= 2 and found in (sorted(found), sorted(found, reverse=True)):
            unit_col = next(
                (c for c in range(grid.n_cols) if UNIT_HEADER.fullmatch(grid.text(row, c).strip())),
                None,
            )
            return Layout(row, years, unit_col)
    return None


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


def unit_candidates(text: str) -> list[str]:
    """Each parenthesized part of `text` and its word suffixes, longest first:
    "(Scope 1 and 2 mtCO2e/$M revenue)" -> ..., "mtCO2e/$M revenue", "revenue". A suffix never
    leaves out a scale word: "(billions of gallons)" gives no "gallons", which would make the
    value a billion times too small; the whole is read as billion gallons or not at all."""
    out = []
    for part in PARENS.findall(text):
        words = part.split()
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
) -> str | None:
    """The unit of a value: "%" when the cell says so, else what `find_unit` finds in the
    table, else `hint` (a unit an LLM read), if the dimension knows it and the row, its Unit
    cell or a group row above really writes it. A unit the table does not show is no unit."""
    if percent and dimension.factor("%") is not None:
        return "%"
    unit = find_unit(dimension, unit_cell, label, groups)
    written = unit_key(" ".join([unit_cell, label, *groups]))
    known = bool(hint) and dimension.factor(hint) is not None
    if unit is None and known and unit_key(hint) and unit_key(hint) in written:
        return hint
    return unit


def labels_agree(quoted: str, label: str) -> bool:
    """Whether a label an LLM quotes is the row's label (one may contain the other, as in
    "Category 1: ... › GHGP-aligned" for the row "GHGP-aligned")."""
    a, b = label_key(quoted), label_key(label)
    return bool(a and b) and (a in b or b in a)
