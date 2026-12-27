"""Bar charts read as tables, on pages drawn for the tests: no model runs."""

from pathlib import Path

import pytest
from fpdf import FPDF

from esg.extraction import charts
from esg.extraction.tables import Grid, layout

PINK, GREEN, BLUE, WHITE = (255, 140, 255), (1, 171, 1), (32, 68, 255), (255, 255, 255)
SIZE = 10


class Drawing:
    """A page with bars and words; every word also becomes an element, as the parser gives it."""

    def __init__(self) -> None:
        self.pdf = FPDF(unit="pt", format="A4")
        self.pdf.add_page()
        self.elements: list[dict] = []

    def bar(self, colour: tuple, left: float, top: float, right: float, bottom: float) -> None:
        self.pdf.set_fill_color(*colour)
        self.pdf.rect(left, top, right - left, bottom - top, style="F")

    def word(self, text: str, left: float, top: float, kind: str = "figure_text") -> None:
        self.pdf.set_font("helvetica", size=SIZE)
        self.pdf.text(left, top + SIZE * 0.8, text)
        width = self.pdf.get_string_width(text)
        self.elements.append({
            "doc_id": "acme_fy2025_upload", "type": kind, "page": 1, "text": text,
            "element_id": f"#/texts/{len(self.elements)}", "section_path": ["Safety"],
            "bbox": [left, top, left + width, top + SIZE],
        })  # fmt: skip

    def legend(self, names: dict[str, tuple], left: float, top: float) -> None:
        for n, (name, colour) in enumerate(names.items()):
            self.bar(colour, left - 9, top + 16 * n + 3, left - 4, top + 16 * n + 8)
            self.word(name, left, top + 16 * n)

    def read(self, tmp_path: Path) -> list[dict]:
        path = tmp_path / "chart.pdf"
        self.pdf.output(str(path))
        self.path = path
        return charts.charts(self.elements, path)


def rows(chart: dict) -> dict[str, list[str]]:
    grid = Grid.from_table(chart)
    return {grid.text(r, 0): [grid.text(r, c) for c in range(1, grid.n_cols)] for r in grid.rows}


NAMES = {"Operations": PINK, "Contractors": GREEN, "Combined": BLUE}


def lying(values: dict[str, list[float]], names: dict[str, tuple] = NAMES) -> Drawing:
    """Lying bars, the newest year on top, the number beyond each bar's end; the words are listed
    with the middle bar first, as Micron's report has them."""
    d = Drawing()
    d.word("Recordable injury rate", 60, 60, "section_header")
    for n, (year, numbers) in enumerate(values.items()):
        top = 100 + 90 * n
        d.word(year, 60, top + 24)
        for k in (1, 0, 2)[: len(numbers)]:
            end = 110 + 600 * numbers[k]
            d.bar(list(names.values())[k], 110, top + 24 * k, end, top + 24 * k + 10)
            d.word(f"{numbers[k]:.2f}", end + 6, top + 24 * k)
    d.legend(names, 70, 110 + 90 * len(values))
    d.word("Rates are based on 200,000 hours worked.", 60, 180 + 90 * len(values), "text")
    return d


def test_a_number_belongs_to_the_series_of_its_bars_colour(tmp_path: Path) -> None:
    [chart] = lying({"FY25": [0.10, 0.17, 0.12], "FY24": [0.13, 0.14, 0.13]}).read(tmp_path)
    assert rows(chart) == {
        "Recordable injury rate": ["FY24", "FY25"],  # in the order of time
        "Contractors": ["0.14", "0.17"],
        "Operations": ["0.13", "0.10"],
        "Combined": ["0.13", "0.12"],
    }
    assert layout(Grid.from_table(chart)).years == {1: 2024, 2: 2025}
    assert chart["source"] == "chart" and chart["section_path"][-1] == "Recordable injury rate"
    assert chart["notes"] == ["Rates are based on 200,000 hours worked."]


def upright(names: dict[str, tuple], values: dict[str, list[tuple[float, bool]]]) -> Drawing:
    """Stacked upright bars; each part's number on the part, `True` for one above the bar."""
    d = Drawing()
    d.word("Carbon footprint (MMT CO2e)", 100, 40, "caption")
    for n, (year, parts) in enumerate(values.items()):
        left, foot = 120 + 90 * n, 400.0
        for (value, above), colour in zip(parts, [*names.values(), WHITE], strict=False):
            if above:
                d.word(f"{value:.2f}", left + 8, foot - 14)
                continue
            d.bar(colour, left, foot - 60, left + 40, foot)
            d.word(f"{value:.2f}", left + 8, foot - 35)
            foot -= 60
        d.word(year, left + 9, 410)
    if names:
        d.legend(names, 280, 220)
    return d


def test_of_a_stacked_bar_the_parts_are_read_and_not_the_total(tmp_path: Path) -> None:
    names = {"Scope 1": GREEN, "Scope 2": PINK}
    years = {"2021": [(9.62, False), (5.27, False), (14.89, True)],
             "2022": [(12.11, False), (4.07, False), (16.18, True)]}  # fmt: skip
    [chart] = upright(names, years).read(tmp_path)
    assert rows(chart) == {
        "Carbon footprint (MMT CO2e)": ["2021", "2022"],
        "Scope 1": ["9.62", "12.11"],
        "Scope 2": ["5.27", "4.07"],
    }


def one_series(numbers: list[str], extra: bool = False) -> Drawing:
    d = Drawing()
    d.word("Worldwide recordable incident rate", 100, 40, "caption")
    for n, number in enumerate(numbers):
        shade = 90 + 40 * n  # a lighter bar each year: no legend, so the colour says nothing
        d.bar((0, shade, shade), 120 + 90 * n, 150 + 20 * n, 160 + 90 * n, 300)
        d.word(number, 128 + 90 * n, 134 + 20 * n)
        d.word(str(2023 + n), 128 + 90 * n, 306)
    if extra:
        d.word("9.9", 300, 200)
        d.word("8.8", 131, 170)
    return d


def test_a_total_beyond_a_stacked_bar_is_of_no_series(tmp_path: Path) -> None:
    d = Drawing()  # the parts carry no numbers, only the total above them (Equinix FY2025)
    for n, total in enumerate(["2,507", "2,509"]):
        left = 120 + 90 * n
        d.bar(GREEN, left, 390, left + 40, 400)
        d.bar(PINK, left, 200, left + 40, 390)
        d.word(total, left + 6, 186)
        d.word(str(2024 + n), left + 9, 410)
    d.legend({"Scope 1": GREEN, "Scope 2": PINK}, 280, 250)
    assert d.read(tmp_path) == []


def test_years_in_the_legend_are_no_axis(tmp_path: Path) -> None:
    d = Drawing()  # two bars a region, one per year (Equinix's employees by region)
    for n, (number, colour) in enumerate([("5,056", PINK), ("5,493", GREEN)]):
        d.bar(colour, 120 + 60 * n, 200, 170 + 60 * n, 380)
        d.word(number, 130 + 60 * n, 186)
    d.word("Americas", 150, 384)
    d.legend({"2021": PINK}, 130, 400)
    d.legend({"2022": GREEN}, 190, 400)
    assert d.read(tmp_path) == []


def test_a_chart_without_a_legend_is_read_by_its_title(tmp_path: Path) -> None:
    [chart] = one_series(["6.7", "5.1", "4.7"]).read(tmp_path)
    grid = Grid.from_table(chart)
    assert grid.text(0, 0) == grid.text(1, 0) == "Worldwide recordable incident rate"
    assert [grid.text(1, c) for c in (1, 2, 3)] == ["6.7", "5.1", "4.7"]


@pytest.mark.parametrize(
    "drawing",
    [
        one_series(["6.7", "5.1", "4.7"], extra=True),
        lying({"FY25": [0.10, 0.17], "FY24": [0.13, 0.14]}, {"Men": GREEN, "Women": GREEN}),
        lying({"FY25": [0.10, 0.17, 0.12]}),
    ],
    ids=["two numbers in a year", "two series of one colour", "one year"],
)
def test_a_chart_that_is_not_sure_gives_nothing(drawing: Drawing, tmp_path: Path) -> None:
    assert drawing.read(tmp_path) == []


def test_the_index_holds_the_rows_instead_of_the_loose_words(tmp_path: Path) -> None:
    d = lying({"FY25": [0.10, 0.17, 0.12], "FY24": [0.13, 0.14, 0.13]})
    d.read(tmp_path)
    out = charts.in_place(d.elements, d.path)
    kinds = [e["type"] for e in out]
    assert kinds == ["section_header", "table", "text"]


def test_only_a_chart_about_a_kpi_goes_to_the_model() -> None:
    chart = {"cells": [{"col": 0, "text": "Recordable injury rate"}, {"col": 1, "text": "2025"}]}
    assert charts.about(chart, ["Total recordable incident rate", "Scope 1"])
    assert not charts.about(chart, ["Scope 1", "Total energy use rate"])  # "rate" says nothing
