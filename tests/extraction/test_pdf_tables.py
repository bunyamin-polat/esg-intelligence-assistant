from collections import Counter
from pathlib import Path

import pytest
from fpdf import FPDF

from esg import llm
from esg.extraction import mapper
from esg.extraction.pdf_tables import carry_headers, readable
from esg.extraction.schema import load_schema
from esg.extraction.values import parse_value

COLUMNS = {"label": 40, "FY25": 300, "FY24": 380, "FY23": 460, "reference": 540}


@pytest.fixture
def water_pdf(tmp_path: Path) -> Path:
    """A page like NVIDIA p. 32: a year header, a reference column, a superscript marker."""
    pdf = FPDF(unit="pt", format="A4")
    pdf.add_page()
    pdf.set_font("helvetica", size=10)
    rows = [
        (100, ["Metric", "FY25", "FY24", "FY23", "Reference Indicator"]),
        (120, ["Water withdrawal", "409,814", "382,636", "376,656", "GRI 303-3"]),
        (140, ["Scope 1", "12,952", "11,896", "9,672", "GRI 305-1"]),
    ]
    for y, texts in rows:
        for x, text in zip(COLUMNS.values(), texts, strict=True):
            pdf.text(x, y, text)
    width = pdf.get_string_width("12,952")
    pdf.set_font("helvetica", size=5)
    pdf.text(COLUMNS["FY25"] + width + 0.5, 136, "1")  # the footnote marker, raised and small
    path = tmp_path / "water.pdf"
    pdf.output(str(path))
    return path


def broken_table() -> dict:
    """The parser merged everything into one cell, so no row names the years."""
    text = "Metric FY25 FY24 FY23 Water withdrawal 409,814 382,636 376,656 Scope 1 12,952 1"
    cell = {"row": 0, "col": 0, "col_span": 4, "text": text, "bbox": [30.0, 85.0, 600.0, 150.0]}
    return {
        "type": "table",
        "page": 1,
        "element_id": "#/tables/3",
        "bbox": [30.0, 85.0, 600.0, 150.0],
        "cells": [cell],
    }


def test_a_table_without_year_header_is_rebuilt_from_the_pdf_words(water_pdf: Path) -> None:
    assert readable(broken_table(), None) is None  # without the PDF it stays unreadable
    table, grid, lay = readable(broken_table(), water_pdf)
    assert table["source"] == "pdf_words" and table["element_id"] == "#/tables/3"
    assert lay.years == {1: 2025, 2: 2024, 3: 2023}
    rows = {grid.text(r, 0): [grid.text(r, c) for c in (1, 2, 3)] for r in grid.rows}
    assert rows["Water withdrawal"] == ["409,814", "382,636", "376,656"]
    assert rows["Scope 1"][0] == "12,952 1"  # the superscript stays apart from the number
    assert parse_value(rows["Scope 1"][0]).footnote == "1"
    assert not any("GRI" in text for texts in rows.values() for text in texts)
    cell = grid.cell(next(r for r in grid.rows if grid.text(r, 0) == "Water withdrawal"), 1)
    left, top, right, bottom = cell["bbox"]
    assert 295 < left < 305 and 105 < top < 125  # the word's own place on the page


def test_a_readable_table_is_left_as_parsed(water_pdf: Path) -> None:
    good = {
        "type": "table",
        "page": 1,
        "element_id": "#/tables/4",
        "bbox": [30.0, 85.0, 600.0, 150.0],
        "cells": [
            {"row": 0, "col": 1, "text": "FY25"},
            {"row": 0, "col": 2, "text": "FY24"},
            {"row": 1, "col": 0, "text": "Scope 1"},
        ],
    }
    table, _, lay = readable(good, water_pdf)
    assert table is good and lay.years == {1: 2025, 2: 2024}


def test_the_mapper_reads_a_rebuilt_table(water_pdf, monkeypatch: pytest.MonkeyPatch) -> None:
    schema = load_schema()
    rows_model = mapper.output_model(tuple(schema.metrics))
    answer = rows_model(
        rows=[{"row": 2, "label": "Scope 1", "metric": "scope1", "unit": "",
               "boundary": "ghg_protocol"}]
    )  # fmt: skip
    monkeypatch.setattr(llm, "ask", lambda prompt, output, config: answer)
    monkeypatch.setattr(mapper, "pdf_of", lambda doc_id: water_pdf)
    stats: Counter = Counter()
    found = mapper.extract(mapper.MAPPER, "r", [broken_table()], schema, stats, pdf_fallback=True)
    assert [(o.fiscal_year, o.value) for o in found] == [
        (2025, 12952),
        (2024, 11896),
        (2023, 9672),
    ]
    assert stats["tables_rebuilt_from_pdf"] == 1
    assert mapper.extract(mapper.MAPPER, "r", [broken_table()], schema, pdf_fallback=False) == []


def piece(n_columns: int) -> dict:
    """A later piece of a table the parser cut up: its rows only, the year header above it."""
    cells = [{"row": 0, "col": c, "text": "x"} for c in range(n_columns)]
    box = [30.0, 110.0, 600.0, 150.0]  # below the header line at y 100
    return {"type": "table", "page": 1, "element_id": "#/tables/5", "bbox": box, "cells": cells}


def test_a_piece_without_a_header_takes_the_year_line_above_it(water_pdf: Path) -> None:
    table, grid, lay = readable(piece(4), water_pdf)  # a label and three value columns
    assert table["source"] == "pdf_words" and lay.years == {1: 2025, 2: 2024, 3: 2023}
    rows = {grid.text(r, 0): [grid.text(r, c) for c in (1, 2, 3)] for r in grid.rows}
    assert rows["Water withdrawal"] == ["409,814", "382,636", "376,656"]


def test_a_year_line_above_with_another_number_of_columns_is_no_header(water_pdf: Path) -> None:
    assert readable(piece(6), water_pdf) is None  # five value columns, three years: other rows


def test_a_footnote_digit_drawn_smaller_and_raised_stays_apart(monkeypatch) -> None:
    from esg.extraction import pdf_tables
    from esg.extraction.pdf_tables import Char, cell_text

    def char(text: str, x: float, glyph: float = 9.8, bottom: float = 594.2) -> Char:
        return Char(text, (x, 100.0, x + 5.0, 117.1), glyph, bottom)  # one font size: 17.1

    chars = (  # "3.31" then a "1" with half the ink, 6 points higher (a PDF scaled by a matrix)
        char("3", 0), char(".", 5, glyph=1.6), char("3", 10), char("1", 15, glyph=9.4),
        char("1", 20, glyph=4.9, bottom=600.2), char("C", 40), char("O", 45),
        char("2", 50, glyph=4.9, bottom=591.0),  # a subscript sits lower: no footnote
    )  # fmt: skip
    monkeypatch.setattr(pdf_tables, "page_chars", lambda path, page: chars)
    assert cell_text(Path("x.pdf"), 1, [0, 100, 25, 118]) == "3.31 1"
    assert cell_text(Path("x.pdf"), 1, [40, 100, 55, 118]) == "CO2"


def test_rows_between_the_year_line_and_a_piece_belong_to_the_table(water_pdf: Path) -> None:
    lower = piece(4) | {"bbox": [30.0, 128.0, 600.0, 150.0]}  # the parser took the last row alone
    table, grid, _ = readable(lower, water_pdf)
    assert [grid.text(r, 0) for r in grid.rows] == ["Metric", "Water withdrawal", "Scope 1"]
    assert grid.text(1, 1) == "409,814" and table["element_id"] == "#/tables/5"


def paged(
    page: int, rows: list[list[str]], section: str = "Environmental data", shift: float = 0.0
):
    cells = [
        {"row": r, "col": c, "text": text,
         "bbox": [100.0 * c + shift, 20.0 * r, 100.0 * c + 60 + shift, 20.0 * r + 10]}
        for r, row in enumerate(rows) for c, text in enumerate(row)
    ]  # fmt: skip
    return {"type": "table", "page": page, "element_id": f"#/tables/{page}", "cells": cells,
            "bbox": [0.0, 0.0, 400.0, 200.0], "section_path": [section]}  # fmt: skip


REST = [["Total Scope 1 Emissions (MTCO2e)", "2,335", "2,892"], ["Atlanta", "43", "7 64"]]


def test_a_table_that_goes_on_over_the_page_keeps_its_years() -> None:
    first = paged(86, [["", "2020", "2021"], ["Total Absolute Energy Use (GWh)", "124", "108"]])
    text = {"type": "text", "page": 87, "text": "a caption", "bbox": [0, 0, 1, 1]}
    elements = [first, text, paged(87, REST), paged(88, REST)]
    out = carry_headers(elements, None)
    assert out[0] is first and out[1] is text
    for table in out[2:]:  # page 88 takes them from page 87, which has them from page 86
        _, grid, lay = readable(table, None)
        assert lay.years == {1: 2020, 2: 2021} and lay.header_row == -1
        assert (grid.text(0, 0), grid.text(0, 2)) == (REST[0][0], "2,892")


@pytest.mark.parametrize(
    "rest",
    [
        paged(88, REST),  # a page lies between
        paged(87, REST, section="Social data"),
        paged(87, [[*row, "x"] for row in REST]),  # another number of columns
        paged(87, REST, shift=60.0),  # its columns stand elsewhere
        paged(87, [["Goal", "Actions", "Status"], ["Cut emissions", "New tools", "On track"]]),
        paged(87, [["", "FY22", "Target"], *REST]),  # it names a year of its own
    ],
    ids=["page", "section", "columns", "place", "words", "own year"],
)
def test_another_table_takes_no_years_from_the_page_before(rest) -> None:
    first = paged(86, [["", "2020", "2021"], ["Total Absolute Energy Use (GWh)", "124", "108"]])
    assert carry_headers([first, rest], None)[1] is rest
