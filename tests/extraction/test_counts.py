"""The share of women computed from a table's numbers of employees by gender."""

import pytest

from esg.extraction import checks, counts
from esg.extraction.records import Observation
from esg.extraction.schema import load_schema
from esg.extraction.tables import Grid, layout, sections

SCHEMA = load_schema()


def table(rows: list[list[str]]) -> dict:
    cells = [
        {
            "row": r,
            "col": c,
            "text": text,
            "bbox": [100.0 * c, 20.0 * r, 100.0 * c + 50, 20.0 * r + 10],
        }
        for r, row in enumerate(rows)
        for c, text in enumerate(row)
    ]
    return {"type": "table", "page": 99, "element_id": "#/tables/8", "cells": cells}


def shares(
    rows: list[list[str]], section: str = "Social Performance Indicators"
) -> list[Observation]:
    one = table(rows)
    grid = Grid.from_table(one)
    return counts.shares(
        "amd_fy2025_crr", one, grid, sections(grid, layout(grid)), SCHEMA, [section]
    )


AMD = [
    ["Headcount, Year-end", "2024", "2025"],
    ["Total Workforce xlviii", "39,691", "45,842"],
    ["Employees by Gender", "", ""],
    ["Male", "21,737", "24,105"],
    ["Female", "6,605", "7,253"],
    ["Genderqueer lii", "n/a", "1"],
    ["Employees by Work Status", "", ""],
]


def test_the_share_is_of_the_employees_the_breakdown_counts() -> None:
    found = shares(AMD)  # 7,253 of 31,359: not of the workforce with its contractors
    assert [(o.fiscal_year, o.value, o.unit, o.cell_text) for o in found] == [
        (2024, 23.3, "%", "6,605"),
        (2025, 23.1, "%", "7,253"),
    ]
    assert {o.flags for o in found} == {("computed_share",)}
    assert found[1].bbox == (200.0, 80.0, 250.0, 90.0)  # the cell of the women's number


@pytest.mark.parametrize(
    ("rows", "section"),
    [
        (
            [["Headcount", "2024", "2025"], ["Male", "77%", "76%"], ["Female", "23%", "24%"]],
            "Workforce",
        ),
        (
            [["New hires", "2024", "2025"], ["Male", "700", "760"], ["Female", "230", "240"]],
            "Employees",
        ),
        (
            [["Headcount", "2024", "2025"], ["Male", "70", "76"], ["Female", "23", "24"]],
            "Senior Management",
        ),
        (
            [["Patients", "2024", "2025"], ["Male", "700", "760"], ["Female", "230", "240"]],
            "Health",
        ),
        (
            [["Headcount", "2024", "2025"], ["Female", "230", "240"], ["Asia", "700", "760"]],
            "Workforce",
        ),
        (
            [["Employees", "2024", "2025"], ["Male", "700", "n/a"], ["Female", "n/a", "240"]],
            "Workforce",
        ),
    ],
    ids=["shares", "new hires", "managers", "no employees", "no men", "a number missing"],
)
def test_nothing_is_computed_unless_the_breakdown_is_sure(rows, section) -> None:
    assert shares(rows, section) == []


def test_a_share_the_report_states_wins_over_a_computed_one() -> None:
    computed = shares(AMD)
    stated = Observation.at_cell(
        SCHEMA, table(AMD), {"text": "23%"}, row=9, col=1, doc_id="amd_fy2025_crr",
        metric=counts.METRIC, fiscal_year=2025, value=23.0, unit="%", label="Women",
        method="llm_mapper",
    )  # fmt: skip
    kept = checks.check([*computed, stated], SCHEMA)
    assert [(o.fiscal_year, o.value, o.flags) for o in kept] == [
        (2024, 23.3, ("computed_share",)),
        (2025, 23.0, ()),
    ]
