import pytest

from esg.extraction import rules
from esg.extraction.schema import load_schema
from esg.extraction.tables import Grid, find_unit, layout, year_of


def table(rows: list[list[str]], page: int = 29) -> dict:
    """A clean table record; a row of one cell spans every column, like a group row."""
    width = max(len(r) for r in rows)
    cells = []
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            span = width if len(row) == 1 else 1
            box = [40.0 + 100 * c, 100.0 + 20 * r, 130.0 + 100 * c, 115.0 + 20 * r]
            cells.append({"row": r, "col": c, "col_span": span, "text": text, "bbox": box})
    return {"type": "table", "page": page, "element_id": "#/tables/1", "cells": cells}


NVIDIA_LIKE = table(
    [
        ["Metric", "FY25", "FY24", "Reference Indicator"],
        ["GHG Emissions (MT CO2e)"],
        ["Scope 1", "12,952 1", "11,896", "GRI 305-1"],
        ["Scope 2, market-based", "0", "40,555", "GRI 305-2"],
        ["Fuels purchased", "41,066", "43,388", ""],
        ["Renewable electricity percentage (%)", "100%", "76%", ""],
        ["GHG emissions intensity (Scope 1 and 2 mtCO 2 e/$M revenue)", "0.1", "0.9", ""],
        ["Water withdrawal Water consumption", "409,814 141,772", "134,219", ""],
    ]
)
ALPHABET_LIKE = table(
    [
        ["GHG emissions 194, 195", "Unit", "2024", "2025"],
        ["Operational emissions"],
        ["Scope 1", "tCO 2 e", "71,700", "86,100"],
        ["Category 1: Purchased goods and services"],
        ["GHGP-aligned", "tCO 2 e", "3,584,000", "4,023,000"],
    ],
    page=90,
)


@pytest.mark.parametrize(
    ("text", "year"),
    [
        ("FY25", 2025),
        ("FY2025", 2025),
        ("FY 24", 2024),
        ("2025", 2025),
        ("fy23", 2023),
        ("CY22", 2022),
        ("FY244", 2024),
        ("FY25 4,5", 2025),
        ("CY22 3", 2022),
        ("FY25⁵", 2025),
        ("FY2024 3", 2024),
        ("2019 (Baseline)", 2019),  # Equinix: a note on the year's column
        ("FY2023 (restated)", 2023),
    ],  # Micron: calendar years, and footnote marks glued or apart
)
def test_reads_fiscal_years_from_headers(text: str, year: int) -> None:
    assert year_of(text) == year


@pytest.mark.parametrize(
    "text",
    ["Metric", "25", "1999", "2025 1", "Unit", "CY30 target", "FY25,", "2030 (target)",
     "FY30 (Goal)", "(2025)"],
)  # fmt: skip
def test_other_header_cells_are_no_years(text: str) -> None:
    assert year_of(text) is None


def test_layout_finds_year_columns_and_the_unit_column() -> None:
    nvidia = layout(Grid.from_table(NVIDIA_LIKE))
    assert (nvidia.header_row, nvidia.years, nvidia.unit_col) == (0, {1: 2025, 2: 2024}, None)
    alphabet = layout(Grid.from_table(ALPHABET_LIKE))
    assert (alphabet.years, alphabet.unit_col) == ({2: 2024, 3: 2025}, 1)


def test_finds_the_unit_in_the_unit_column_label_or_group_row() -> None:
    dims = load_schema().dimensions
    assert find_unit(dims["emissions"], "tCO 2 e", "Scope 1", []) == "tCO 2 e"
    assert find_unit(dims["emissions"], "", "Scope 1", ["GHG Emissions (MT CO2e)"]) == "MT CO2e"
    assert find_unit(dims["energy"], "", "Total energy consumption (MWh)", []) == "MWh"
    assert find_unit(dims["volume"], "", "Water withdrawal", ["Energy (MWh)"]) is None


def test_rules_map_matching_rows_with_values_units_and_footnotes() -> None:
    found = rules.extract("r", [NVIDIA_LIKE], load_schema())
    assert [(o.metric, o.fiscal_year, o.value, o.unit, o.footnote) for o in found] == [
        ("scope1", 2025, 12952, "MT CO2e", "1"),
        ("scope1", 2024, 11896, "MT CO2e", None),
        ("scope2_market", 2025, 0, "MT CO2e", None),
        ("scope2_market", 2024, 40555, "MT CO2e", None),
        ("renewable_electricity_share", 2025, 100, "%", None),
        ("renewable_electricity_share", 2024, 76, "%", None),
    ]  # "Fuels purchased" and the intensity are no schema metrics; the merged water row
    # matches no label
    first = found[0]
    assert (first.page, first.row, first.col, first.value_std) == (29, 2, 1, 12952)
    assert first.bbox == (140.0, 140.0, 230.0, 155.0)
    assert first.cell_text == "12,952 1" and first.method == "rules"


def test_rules_read_a_unit_column_but_miss_rows_named_by_their_group() -> None:
    found = rules.extract("r", [ALPHABET_LIKE], load_schema())
    assert [(o.metric, o.fiscal_year, o.value_std) for o in found] == [
        ("scope1", 2024, 71700),
        ("scope1", 2025, 86100),
    ]  # "GHGP-aligned" under "Category 1: ..." is Scope 3 category 1, which rules cannot see


def test_a_micron_header_with_calendar_years_and_notes_has_its_year_and_unit_columns() -> None:
    micron = layout(Grid.from_table(table([
        ["", "Unit2", "CY22 3", "CY23 4", "FY24 4,5", "FY25 4,5"],
        ["Scope 1 (operations)", "MTCO2e", "2,576,151", "2,505,069", "2,574,449", "2,280,963"],
    ])))  # fmt: skip
    assert micron is not None
    assert (micron.years, micron.unit_col) == ({2: 2022, 3: 2023, 4: 2024, 5: 2025}, 1)


def test_years_out_of_order_are_a_sentence_not_a_header() -> None:
    prose = table([
        ["by", "CY30", "from the", "CY20", "baseline", "CY50"],
        ["Scope 1", "", "", "42%", "", ""],
    ])  # fmt: skip
    assert layout(Grid.from_table(prose)) is None
    falling = layout(Grid.from_table(table([["Metric", "FY25", "FY24", "FY23"]])))
    assert falling is not None and falling.years == {1: 2025, 2: 2024, 3: 2023}


def test_micron_unit_columns_name_known_water_and_waste_units() -> None:
    dims = load_schema().dimensions
    assert (
        find_unit(dims["volume"], "Thousand m 3", "Total water consumption", []) == "Thousand m 3"
    )
    assert dims["volume"].factor("Thousand m 3") == 1000
    assert find_unit(dims["mass"], "Metric ton", "Total waste", []) == "Metric ton"


def test_the_header_rows_label_gives_the_unit_of_its_rows() -> None:
    energy = table([["Energy (MWh)", "FY23", "FY22"], ["Energy used", "496,901", "424,997"]])
    found = rules.extract("r", [energy], load_schema())  # NVIDIA FY23 p. 38
    assert [(o.metric, o.fiscal_year, o.unit) for o in found] == [
        ("energy_consumption", 2023, "MWh"),
        ("energy_consumption", 2022, "MWh"),
    ]


def test_a_header_with_column_groups_is_no_header() -> None:
    groups = table([
        ["Waste", "Hazardous", "Hazardous", "Total", "Total"],
        ["", "2022", "2023", "2022", "2023"],  # the years again for each group
        ["Total", "33 900", "12 779", "1 811 947", "1 564 810"],
    ])  # fmt: skip
    assert layout(Grid.from_table(groups)) is None  # rather than read "Total" from "Hazardous"
    spanning = {"type": "table", "page": 1, "element_id": "#/tables/2", "cells": [
        {"row": 0, "col": 0, "text": "Metric"},
        {"row": 0, "col": 1, "col_span": 2, "text": "FY25"},  # one cell over two columns
        {"row": 0, "col": 3, "text": "FY24"},
    ]}  # fmt: skip
    assert layout(Grid.from_table(spanning)).years == {1: 2025, 3: 2024}


def test_a_unit_never_loses_its_scale_word() -> None:
    from esg.extraction.tables import unit_candidates

    label = "Total water withdrawn (billions of gallons) 3"  # Intel 2021
    assert unit_candidates(label) == ["billions of gallons"]  # never "gallons" alone
    water = load_schema().dimensions["volume"]
    assert find_unit(water, "", label, []) == "billions of gallons"
    assert find_unit(water, "", "Water (in billions)", []) is None  # a scale with no unit
