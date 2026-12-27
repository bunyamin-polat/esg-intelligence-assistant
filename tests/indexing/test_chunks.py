"""The three chunking strategies of experiment E5, on hand-made clean elements."""

from pathlib import Path

import pytest

from esg.indexing.chunks import STRATEGIES, chunk_elements


def element(n: int, kind: str, text: str, page: int = 1, section: tuple[str, ...] = ("Water",)):
    return {
        "doc_id": "r",
        "element_id": f"#/{'tables' if kind == 'table' else 'texts'}/{n}",
        "type": kind,
        "page": page,
        "bbox": [10.0, 10.0 * n, 100.0, 10.0 * n + 8],
        "boxes": [{"page": page, "bbox": [10.0, 10.0 * n, 100.0, 10.0 * n + 8]}],
        "section_path": [] if kind == "section_header" else list(section),
        "text": text,
    }


def words(n: int, word: str = "water") -> str:
    return " ".join([word] * n)


ELEMENTS = [
    element(0, "section_header", "## Water"),
    element(1, "figure_text", "36,000"),  # a number and its label, two tiny elements
    element(2, "figure_text", "Employees globally"),
    element(3, "text", words(60)),
    element(4, "table", "| Metric | FY25 |\n| --- | --- |\n| Water withdrawal | 409,814 |"),
    element(5, "text", words(50, "waste"), page=2, section=("Waste",)),
]


def test_element_chunks_keep_tables_whole_and_join_tiny_elements() -> None:
    chunks = chunk_elements(ELEMENTS, "element")
    assert [c.element_ids for c in chunks] == [
        ("#/texts/1", "#/texts/2", "#/texts/3"),  # tiny elements join the next one
        ("#/tables/4",),
        ("#/texts/5",),
    ]
    assert chunks[0].text.startswith("Water\n36,000\nEmployees globally\nwater")
    assert chunks[1].text.endswith("| Water withdrawal | 409,814 |")
    assert chunks[2].pages == (2,) and chunks[2].text.startswith("Waste\n")


def test_tiny_elements_do_not_cross_sections_or_pages() -> None:
    elements = [
        element(1, "figure_text", "84%"),
        element(2, "text", words(40, "waste"), page=2),
    ]
    chunks = chunk_elements(elements, "element")
    assert [c.element_ids for c in chunks] == [("#/texts/1",), ("#/texts/2",)]


def test_fixed_chunks_are_windows_of_words_with_overlap() -> None:
    elements = [element(i, "text", words(100, f"w{i}")) for i in range(1, 9)]  # 800 words
    chunks = chunk_elements(elements, "fixed", size=380, overlap=50)
    assert [len(c.text.split()) for c in chunks] == [380, 380, 140]
    assert chunks[0].text.split()[-50:] == chunks[1].text.split()[:50]
    assert chunks[0].element_ids == ("#/texts/1", "#/texts/2", "#/texts/3", "#/texts/4")
    assert chunks[1].element_ids[0] == "#/texts/4"  # the overlap reaches back into element 4


def test_section_chunks_group_a_section_and_split_long_ones() -> None:
    elements = [
        element(1, "text", words(200)),
        element(2, "text", words(200)),
        element(3, "table", "| a | b |"),
        element(4, "text", words(30)),
        element(5, "text", words(30, "waste"), section=("Waste",)),
    ]
    chunks = chunk_elements(elements, "section", size=380)
    assert [c.element_ids for c in chunks] == [
        ("#/texts/1",),  # 200 + 200 words would pass 380: split at the element
        ("#/texts/2",),
        ("#/tables/3",),  # a table is its own chunk
        ("#/texts/4",),
        ("#/texts/5",),  # another section
    ]
    assert all(c.text.startswith(("Water\n", "Waste\n")) for c in chunks)


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_every_chunk_carries_its_provenance(strategy: str) -> None:
    chunks = chunk_elements(ELEMENTS, strategy)
    ids = [c.chunk_id for c in chunks]
    assert len(set(ids)) == len(ids) and ids[0] == f"r:{strategy}:0"
    covered = {eid for c in chunks for eid in c.element_ids}
    assert covered >= {e["element_id"] for e in ELEMENTS if e["type"] != "section_header"}
    for c in chunks:
        assert c.doc_id == "r" and c.strategy == strategy and c.text.strip()
        assert len(c.boxes) >= len(c.element_ids) and set(c.pages) == {p for p, _ in c.boxes}


def table_element(rows: list[list[str]]) -> dict:
    width = max(len(r) for r in rows)
    cells = [
        {"row": r, "col": c, "col_span": width if len(row) == 1 else 1, "text": text,
         "bbox": [40.0 + 100 * c, 100.0 + 20 * r, 130.0 + 100 * c, 115.0 + 20 * r]}
        for r, row in enumerate(rows)
        for c, text in enumerate(row)
    ]  # fmt: skip
    table = element(7, "table", "| markdown |", page=29, section=("Climate",))
    return table | {"cells": cells}


GHG_TABLE = table_element(
    [
        ["Metric", "FY25", "FY24"],
        ["GHG Emissions (MT CO2e)"],
        ["Scope 1", "12,952 1", "11,896"],
        ["Scope 2, market-based", "0", "40,555"],
    ]
)


def test_a_table_as_sentences_reads_each_row_with_its_group_and_years() -> None:
    [c] = chunk_elements([GHG_TABLE], "section", tables="sentences")
    assert c.text == (
        "Climate\n"
        "GHG Emissions (MT CO2e) › Scope 1: FY25 12,952 1; FY24 11,896\n"
        "GHG Emissions (MT CO2e) › Scope 2, market-based: FY25 0; FY24 40,555"
    )
    assert c.element_ids == ("#/tables/7",) and c.row is None


def test_a_table_as_rows_makes_one_chunk_per_row_boxed_on_its_cells() -> None:
    chunks = chunk_elements([GHG_TABLE], "section", tables="rows")
    assert [c.text for c in chunks] == [
        "Climate\nGHG Emissions (MT CO2e) › Scope 1: FY25 12,952 1; FY24 11,896",
        "Climate\nGHG Emissions (MT CO2e) › Scope 2, market-based: FY25 0; FY24 40,555",
    ]
    assert [c.row for c in chunks] == [2, 3]
    assert chunks[0].boxes == (
        (29, (40.0, 140.0, 130.0, 155.0)),
        (29, (140.0, 140.0, 230.0, 155.0)),
        (29, (240.0, 140.0, 330.0, 155.0)),
    )


def test_a_table_without_years_uses_its_first_row_as_header() -> None:
    table = table_element([["Site", "Certification"], ["Santa Clara", "LEED Gold"]])
    [c] = chunk_elements([table], "element", tables="sentences")
    assert c.text == "Climate\nSanta Clara: Certification LEED Gold"


def test_a_table_without_years_is_rebuilt_from_the_pdf_when_one_is_given(monkeypatch) -> None:
    import esg.indexing.chunks as chunks_module
    from esg.extraction.tables import Grid, layout

    def rebuilt(table, pdf_path):  # stands in for the PDF words (E4), tested in extraction
        fixed = GHG_TABLE | {"element_id": table["element_id"]}
        grid = Grid.from_table(fixed)
        return fixed, grid, layout(grid)

    monkeypatch.setattr(chunks_module, "readable", rebuilt)
    monkeypatch.setattr(chunks_module, "carry_headers", lambda elements, pdf_path: elements)
    monkeypatch.setattr(chunks_module.charts, "charts", lambda elements, pdf: [])
    broken = table_element([["Water withdrawal Water consumption", "409,814 141,772"]])
    [c] = chunk_elements([broken], "section", tables="sentences", pdf_path=Path("r.pdf"))
    assert "Scope 1: FY25 12,952 1; FY24 11,896" in c.text
    [plain] = chunk_elements([broken], "section", tables="sentences")
    assert "Scope 1" not in plain.text


def test_a_rows_chunk_says_the_unit_that_stands_above_its_table() -> None:
    from esg.indexing.chunks import unit_above

    table = {"section_path": ["Emissions"], "above": ["Emissions", "By type (MTCO 2 e)"]}
    assert unit_above(table) == "By type (MTCO 2 e)"
    assert unit_above(table | {"section_path": ["By type (MTCO 2 e)"]}) == ""  # already there
    assert unit_above({"above": ["Our sites by region (2025)"]}) == ""  # no unit in it
    assert unit_above({"above": ["We cut emissions (tCO2e) " + "at our sites " * 10]}) == ""
