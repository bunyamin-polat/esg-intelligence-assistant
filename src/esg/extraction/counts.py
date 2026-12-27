"""The share of women a table gives as numbers of people.

Some reports write a table of employees by gender in numbers and the share only in a chart (AMD
since its 2022 report). The numbers hold the share, so code computes it: women among all the
employees the rows of that breakdown count. No row of the table states it, so the value is
flagged `computed_share`, cites the cell of the women's number and gives way to a share the
report states (`checks.check`).

A breakdown is read only when it is sure: rows that follow each other, one of women and one of
men, any others only of further answers to the same question ("Genderqueer", "Not declared"),
under words that speak of employees, and none that speak of a part of them (`checks.NEIGHBOURS`:
managers, engineers, new hires, turnover ...).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from esg.extraction.checks import COMPUTED, neighbour, part_of_company
from esg.extraction.records import Observation
from esg.extraction.schema import Schema
from esg.extraction.tables import Grid, Layout, group_rows_above, header_of
from esg.extraction.values import parse_value

METHOD = "share_of_counts"
METRIC = "women_workforce_share"

NOTE = r"(?:\s+(?:[\d,]+|[ivxlc]+))?"  # a footnote mark: "Genderqueer lii"
PEOPLE = r"(?:\s+(?:employees|team members|workers|headcount))?"
WOMEN = re.compile(rf"(?:women|females?){PEOPLE}{NOTE}", re.IGNORECASE)
MEN = re.compile(rf"(?:men|males?){PEOPLE}{NOTE}", re.IGNORECASE)
OTHERS = re.compile(
    r"(?:gender ?queer|non-?binary|gender[- ](?:diverse|fluid|neutral)|other|unknown|unspecified|"
    r"undisclosed|undeclared|no data|not (?:declared|disclosed|specified|stated)|"
    rf"prefer not to)\b.{{0,40}}?{NOTE}",
    re.IGNORECASE,
)
EMPLOYEES = re.compile(r"head ?count|employees|workforce|team members|personnel", re.IGNORECASE)


def breakdowns(grid: Grid) -> list[tuple[int, list[int]]]:
    """(the women's row, every row) of each run of rows that splits people by gender."""
    kinds = {}
    for row in grid.rows:
        label = grid.text(row, 0).strip()
        for kind, pattern in (("women", WOMEN), ("men", MEN), ("other", OTHERS)):
            if pattern.fullmatch(label):
                kinds[row] = kind
    out, run = [], []
    for row in [*grid.rows, None]:
        if row in kinds:
            run.append(row)
            continue
        found = [kinds[r] for r in run]
        if found.count("women") == 1 and found.count("men") == 1:
            out.append((run[found.index("women")], run))
        run = []
    return out


def count(grid: Grid, row: int, col: int) -> float | None:
    """The number of people in a cell; None for a share, a decimal or no number."""
    value = parse_value(grid.text(row, col))
    if value is None or value.percent or value.value != int(value.value):
        return None
    return value.value


def shares(
    doc_id: str,
    table: dict[str, Any],
    grid: Grid,
    found: list[tuple[int, Layout | None]],
    schema: Schema,
    section: Sequence[str] = (),
) -> list[Observation]:
    """The share of women per year, computed from the table's numbers of employees by gender."""
    if METRIC not in schema.metrics:
        return []
    out = []
    for women, rows in breakdowns(grid):
        lay = header_of(found, women)
        if lay is None:
            continue
        above = group_rows_above(grid, lay, women)
        near = [*above[:1], *section]
        if not any(EMPLOYEES.search(t) for t in [*above[:2], *section]) or neighbour(METRIC, near):
            continue
        flags = (COMPUTED,)
        if part_of_company(schema.metrics[METRIC].topic, near):
            flags += ("part_of_company",)
        for col, year in lay.years.items():
            counted = {row: count(grid, row, col) for row in rows}
            men = next(r for r in rows if MEN.fullmatch(grid.text(r, 0).strip()))
            if not counted[women] or not counted[men]:
                continue
            total = sum(n for n in counted.values() if n is not None)
            out.append(
                Observation.at_cell(
                    schema,
                    table,
                    grid.cell(women, col),
                    row=women,
                    col=col,
                    doc_id=doc_id,
                    metric=METRIC,
                    fiscal_year=year,
                    value=round(100 * counted[women] / total, 1),
                    unit="%",
                    label=grid.text(women, 0),
                    method=METHOD,
                    flags=flags,
                )
            )
    return out
