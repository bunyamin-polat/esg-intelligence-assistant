import pytest

from esg.extraction.values import CellValue, number_format, parse_value


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12,952", CellValue(12952)),
        ("12,952 1", CellValue(12952, footnote="1")),  # NVIDIA p. 29
        ("-167,000 11", CellValue(-167000, footnote="11")),  # Apple p. 76
        ("−1,912,000", CellValue(-1912000)),  # Unicode minus
        ("141772", CellValue(141772)),
        ("0", CellValue(0)),
        ("6.3", CellValue(6.3)),
        ("100%", CellValue(100, percent=True)),
        ("84 %", CellValue(84, percent=True)),
        ("<1%", CellValue(1, percent=True, qualifier="<")),
        ("$4.7", CellValue(4.7)),
        ("1,500 B", CellValue(1500, footnote="B")),
        ("35.5 *", CellValue(35.5, footnote="*")),
        ("142,909 a", CellValue(142909, footnote="a")),  # NVIDIA FY23 p. 37
        ("12,346 a, b", CellValue(12346, footnote="a, b")),  # the same page
        ("9,475,854 lxviii", CellValue(9475854, footnote="lxviii")),  # AMD FY22 p. 64
        ("2025 216", CellValue(2025, footnote="216")),  # Alphabet: notes run past 200
        ("1,234 567", CellValue(1234, footnote="567")),
    ],
)
def test_reads_one_value_with_its_marks(text: str, expected: CellValue) -> None:
    assert parse_value(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "409,814 141,772",  # two rows merged into one cell (NVIDIA p. 32)
        "35.5 35.0",  # two values
        "2023 2024",  # two years: the second is no footnote marker
        "1 or scope 2",  # a label spilled into a value column (Alphabet p. 90)
        "Report of Independent Accountants",
        "",
        "n/a",
        "—",
        "12,95",  # not a valid thousands grouping
        "65.10M MTCO 2 e",  # a scale and a unit: not read (T61)
        "87% of these suppliers had public GHG goals in 2024 ix",  # a sentence with a marker
        "33 061",  # thousands set off by a space (Nestlé FY2023), not 33 with note 061
        "-9 622",
        "1\u202f727",  # a narrow no-break space
        "82 779 476",
    ],
)
def test_rejects_cells_that_are_not_one_value(text: str) -> None:
    assert parse_value(text) is None


US = ["12,952", "1,234.5", "45%", "0.8", "2025"] * 20  # 40 cells grouped by commas


@pytest.mark.parametrize(
    "cells",
    [
        ["1.234,5", "0,8", "45,2 %", "82.779.476"],  # decimals with a comma (German style)
        ["0,85", "0,12", "1.204,0"] + ["12,952"] * 20,  # few, but a tenth of the grouped cells
    ],
)
def test_a_report_with_decimal_commas_is_not_read(cells: list[str]) -> None:
    found = number_format(cells)
    assert not found.readable and found.decimal_comma


@pytest.mark.parametrize(
    "cells",
    [
        US,
        US + ["0,8", "1.234,5", "4,5 %"],  # three stray cells among many grouped by commas
        ["12", "4,5", "1,2", "3,14"],  # "4,5" may list notes: not counted
        ["82 779 476", "33 061", "12'345"],  # other groupings are not read cell by cell
        [],
    ],
)
def test_a_report_without_them_is_read(cells: list[str]) -> None:
    assert number_format(cells).readable
