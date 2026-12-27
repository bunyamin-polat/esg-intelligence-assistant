"""The LLM methods without a model: `ask` is replaced by canned answers."""

import threading
from collections import Counter
from pathlib import Path

import pytest

from esg import llm
from esg.extraction import mapper
from esg.extraction.schema import load_schema
from esg.extraction.tables import Grid, group_rows_above, groups_of, label_col, layout

SCHEMA = load_schema()
ROWS = mapper.output_model(tuple(SCHEMA.metrics))


def table(rows: list[list[str]]) -> dict:
    width = max(len(r) for r in rows)
    cells = [
        {
            "row": r,
            "col": c,
            "col_span": width if len(row) == 1 else 1,
            "text": text,
            "bbox": [40.0 + 100 * c, 100.0 + 20 * r, 130.0 + 100 * c, 115.0 + 20 * r],
        }
        for r, row in enumerate(rows)
        for c, text in enumerate(row)
    ]
    return {"type": "table", "page": 90, "element_id": "#/tables/7", "cells": cells}


ALPHABET_LIKE = table(
    [
        ["GHG emissions 194, 195", "Unit", "2024", "2025"],
        ["Operational emissions"],
        ["Scope 1", "tCO 2 e", "71,700", "86,100"],
        ["Scope 3"],
        ["GHGP-aligned", "tCO 2 e", "3,584,000", "4,023,000"],
        ["Ambition-based", "tCO 2 e", "834,000", "1,056,000"],
    ]
)


def canned(monkeypatch: pytest.MonkeyPatch, answer) -> list[str]:
    prompts: list[str] = []

    def fake_ask(prompt, output, config):
        prompts.append(prompt)
        return answer

    monkeypatch.setattr(llm, "ask", fake_ask)
    return prompts


def test_table_text_numbers_rows_and_columns_and_shows_a_spanning_cell_once() -> None:
    text = mapper.table_text(Grid.from_table(ALPHABET_LIKE))
    assert text.splitlines()[:3] == [
        "row 0: c0: GHG emissions 194, 195 | c1: Unit | c2: 2024 | c3: 2025",
        "row 1: c0: Operational emissions",
        "row 2: c0: Scope 1 | c1: tCO 2 e | c2: 71,700 | c3: 86,100",
    ]


def test_the_prompt_holds_the_metrics_and_the_table(monkeypatch: pytest.MonkeyPatch) -> None:
    prompts = canned(monkeypatch, ROWS(rows=[]))
    mapper.extract(mapper.MAPPER, "alphabet_fy2025_er", [ALPHABET_LIKE], SCHEMA)
    [prompt] = prompts
    assert "{{" not in prompt
    assert "- scope3: Scope 3 emissions" in prompt
    assert "row 4: c0: GHGP-aligned | c1: tCO 2 e" in prompt
    assert "Report: alphabet_fy2025_er" in prompt and "Page 90" in prompt


def test_mapper_reads_values_of_checked_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    answer = ROWS(
        rows=[
            {"row": 2, "label": "Scope 1", "metric": "scope1", "unit": "tCO2e",
             "boundary": "ghg_protocol"},
            {"row": 4, "label": "GHGP-aligned", "metric": "scope3", "unit": "tCO2e",
             "boundary": "ghg_protocol"},
            {"row": 5, "label": "Ambition-based", "metric": "scope3", "unit": "tCO2e",
             "boundary": "company_specific"},
            {"row": 4, "label": "Scope 2 (market-based)", "metric": "scope2_market",
             "unit": "", "boundary": "ghg_protocol"},  # quotes another row's label
            {"row": 9, "label": "Scope 3", "metric": "scope3", "unit": "",
             "boundary": "ghg_protocol"},  # no such row
        ]
    )  # fmt: skip
    canned(monkeypatch, answer)
    stats: Counter = Counter()
    found = mapper.extract(mapper.MAPPER, "r", [ALPHABET_LIKE], SCHEMA, stats)
    assert [(o.metric, o.fiscal_year, o.value_std, o.boundary) for o in found] == [
        ("scope1", 2024, 71700, "ghg_protocol"),
        ("scope1", 2025, 86100, "ghg_protocol"),
        ("scope3", 2024, 3584000, "ghg_protocol"),
        ("scope3", 2025, 4023000, "ghg_protocol"),
        ("scope3", 2024, 834000, "company_specific"),
        ("scope3", 2025, 1056000, "company_specific"),
    ]
    assert found[3].unit == "tCO 2 e" and (found[3].row, found[3].col) == (4, 3)
    assert (stats["rejected_label"], stats["rejected_no_row"], stats["llm_calls"]) == (1, 1, 1)


def test_an_answer_that_does_not_parse_is_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    canned(monkeypatch, None)
    stats: Counter = Counter()
    assert mapper.extract(mapper.MAPPER, "r", [ALPHABET_LIKE], SCHEMA, stats) == []
    assert stats["invalid_output"] == 1


def test_a_metric_outside_the_schema_is_not_a_valid_answer() -> None:
    with pytest.raises(ValueError):
        ROWS(rows=[{"row": 2, "label": "x", "metric": "revenue", "unit": "",
                    "boundary": "ghg_protocol"}])  # fmt: skip


def test_a_unit_the_table_does_not_write_is_no_unit(monkeypatch: pytest.MonkeyPatch) -> None:
    energy = table(
        [
            ["Metric", "FY25", "FY24"],
            ["Energy (MWh)"],
            ["Renewable electricity purchased", "779,316", "419,980"],
        ]
    )
    answer = ROWS(
        rows=[{"row": 2, "label": "Renewable electricity purchased",
               "metric": "renewable_electricity_share", "unit": "%", "boundary": "ghg_protocol"}]
    )  # fmt: skip  # NVIDIA p. 30: a MWh row mapped to a share, with a "%" the row lacks
    canned(monkeypatch, answer)
    found = mapper.extract(mapper.MAPPER, "r", [energy], SCHEMA)
    assert [(o.value, o.unit, o.value_std) for o in found] == [
        (779316, None, None),
        (419980, None, None),
    ]


ENERGY = table(
    [
        ["Metric", "FY25", "FY24"],
        ["Energy (MWh)"],
        ["Energy purchased", "41,066", "43,388"],
        ["Energy used", "821,200", "598,254"],
    ]
)
BOTH_ROWS = ROWS(
    rows=[
        {"row": 2, "label": "Energy purchased", "metric": "energy_consumption", "unit": "MWh",
         "boundary": "ghg_protocol"},  # a component of the metric, first in the table
        {"row": 3, "label": "Energy used", "metric": "energy_consumption", "unit": "MWh",
         "boundary": "ghg_protocol"},  # the schema's own label
    ]
)  # fmt: skip


def test_one_row_per_metric_keeps_the_row_with_a_schema_label(monkeypatch) -> None:
    canned(monkeypatch, BOTH_ROWS)
    stats: Counter = Counter()
    found = mapper.extract(mapper.MAPPER, "r", [ENERGY], SCHEMA, stats, one_row=True)
    assert [(o.label, o.value) for o in found] == [("Energy used", 821200), ("Energy used", 598254)]
    assert stats["rejected_duplicate"] == 1
    all_rows = mapper.extract(mapper.MAPPER, "r", [ENERGY], SCHEMA, one_row=False)
    assert {o.label for o in all_rows} == {"Energy purchased", "Energy used"}


def test_the_prompt_file_can_be_chosen_per_run(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    prompts = canned(monkeypatch, ROWS(rows=[]))
    (tmp_path / "mine.md").write_text("My own prompt for {{company}}.")
    monkeypatch.setattr(llm, "PROMPTS", tmp_path)
    mapper.extract(mapper.MAPPER, "r", [ENERGY], SCHEMA, prompt="mine.md")
    assert prompts[0].startswith("My own prompt for")


def test_one_row_per_metric_never_keeps_a_group_row_without_values(monkeypatch) -> None:
    answer = ROWS(
        rows=[
            {"row": 3, "label": "Scope 3",
             "metric": "scope3", "unit": "", "boundary": "ghg_protocol"},  # the group row
            {"row": 4, "label": "GHGP-aligned", "metric": "scope3", "unit": "tCO2e",
             "boundary": "ghg_protocol"},
        ]
    )  # fmt: skip  # like Alphabet p. 90: a group row with a schema label but no values
    canned(monkeypatch, answer)
    found = mapper.extract(mapper.MAPPER, "r", [ALPHABET_LIKE], SCHEMA, one_row=True)
    assert [(o.row, o.value) for o in found] == [(4, 3584000), (4, 4023000)]


def test_of_rows_mapped_to_one_metric_the_one_under_its_named_group_wins(monkeypatch) -> None:
    categories_first = table(
        [
            ["GHG emissions", "Unit", "2024", "2025"],
            ["Category 1: Purchased goods and services"],
            ["GHGP-aligned", "tCO 2 e", "2,837,000", "3,000,000"],
            ["Total scope 3"],
            ["GHGP-aligned", "tCO 2 e", "12,967,000", "15,946,000"],
        ]
    )  # like Alphabet p. 90: the same label under a category and under the total (E21)
    answer = ROWS(
        rows=[
            {"row": 2, "label": "GHGP-aligned", "metric": "scope3", "unit": "tCO2e",
             "boundary": "ghg_protocol"},  # a category, mapped to the total by mistake
            {"row": 4, "label": "GHGP-aligned", "metric": "scope3", "unit": "tCO2e",
             "boundary": "ghg_protocol"},
        ]
    )  # fmt: skip
    canned(monkeypatch, answer)
    found = mapper.extract(mapper.MAPPER, "r", [categories_first], SCHEMA, one_row=True)
    assert [(o.row, o.value) for o in found] == [(4, 12967000), (4, 15946000)]


def test_a_scope_2_row_that_names_no_method_is_read_and_flagged(monkeypatch) -> None:
    amazon_like = table(
        [
            ["", "2024", "2025"],
            ["Emissions Category (MMT CO2e)"],
            ["Emissions from Purchased Electricity (Scope 2)", "2.80", "3.74"],
            ["Scope 2 (market-based)"],
            ["Total", "2.81", "3.75"],
        ]
    )  # the method is in neither the row nor its group (Amazon p. 46), then in the group
    answer = ROWS(
        rows=[
            {"row": 2, "label": "Emissions from Purchased Electricity (Scope 2)",
             "metric": "scope2_market", "unit": "MMT CO2e", "boundary": "ghg_protocol"},
            {"row": 4, "label": "Total", "metric": "scope2_location", "unit": "MMT CO2e",
             "boundary": "company_specific"},  # its group names the other method: refused
        ]
    )  # fmt: skip
    canned(monkeypatch, answer)
    found = mapper.extract(mapper.MAPPER, "r", [amazon_like], SCHEMA)
    flagged = {(o.row, o.flags) for o in found}
    assert flagged == {(2, ("method_not_stated",))}
    # a row under a group that names the method is not flagged
    answer.rows[1].metric = "scope2_market"
    found = mapper.extract(mapper.MAPPER, "r", [amazon_like], SCHEMA, one_row=False)
    assert {(o.row, o.flags) for o in found} == {(2, ("method_not_stated",)), (4, ())}


MICRON_LIKE = table(
    [
        ["", "Unit", "CY23", "FY24", "FY25"],
        ["Emissions from operations (scope 1)", "MTCO2e", "2,698,572", "2,574,449", "2,280,963"],
        ["Emissions from purchased energy (scope 2, market-based)", "MTCO2e", "4,138,062",
         "4,002,529", "3,820,977"],
        ["Scope 3", "MTCO2e", "100", "100", "100"],
        ["Total GHG", "MTCO2e", "6,836,634", "6,576,978", "6,101,940"],
    ]
)  # fmt: skip
SCOPES = ROWS(
    rows=[
        {"row": 1, "label": "Emissions from operations (scope 1)", "metric": "scope1",
         "unit": "MTCO2e", "boundary": "ghg_protocol"},
        {"row": 2, "label": "Emissions from purchased energy (scope 2, market-based)",
         "metric": "scope2_market", "unit": "MTCO2e", "boundary": "ghg_protocol"},
    ]
)  # fmt: skip


def test_a_total_row_that_adds_up_scope_1_and_2_is_their_total(monkeypatch) -> None:
    canned(monkeypatch, SCOPES)
    stats: Counter = Counter()
    found = mapper.extract(mapper.MAPPER, "r", [MICRON_LIKE], SCHEMA, stats)
    totals = sorted((o.fiscal_year, o.value) for o in found if o.metric == "scope1_2_market")
    assert totals == [(2023, 6836634), (2024, 6576978), (2025, 6101940)]
    assert stats["total_by_sum"] == 3


def test_a_total_that_does_not_add_up_is_left_out(monkeypatch) -> None:
    with_scope3 = table(
        [
            ["", "Unit", "CY23", "FY24", "FY25"],
            ["Emissions from operations (scope 1)", "MTCO2e", "2,698,572", "2,574,449",
             "2,280,963"],
            ["Emissions from purchased energy (scope 2, market-based)", "MTCO2e", "4,138,062",
             "4,002,529", "3,820,977"],
            ["Total GHG (scopes 1-3)", "MTCO2e", "9,000,000", "9,100,000", "9,200,000"],
        ]
    )  # fmt: skip
    canned(monkeypatch, SCOPES)
    found = mapper.extract(mapper.MAPPER, "r", [with_scope3], SCHEMA)
    assert not [o for o in found if o.metric == "scope1_2_market"]


def share_row(rows: list[list[str]], label: str) -> tuple:
    grid = Grid.from_table(table(rows))
    row = next(r for r in grid.rows if grid.text(r, 0) == label)
    lay = layout(grid)
    mapping = ROWS(
        rows=[{"row": row, "label": label, "metric": "renewable_electricity_share", "unit": "%",
               "boundary": "ghg_protocol"}]
    ).rows[0]  # fmt: skip
    return grid, mapper.Row(mapping, lay, 0, label, group_rows_above(grid, lay, row))


def test_electricity_and_a_total_by_the_other_method_are_not_the_metric(monkeypatch) -> None:
    amd = table(
        [
            ["", "2020", "2021"],
            ["Total Absolute Energy Use (GWh)", "124", "108"],
            ["Electricity (Indirect Energy, GWh)", "116", "101"],
            ["Energy Use (Direct, GWh)", "7", "6"],
            ["Total Scope 1 and 2 Location-based Emissions (MTCO2e)", "50,132", "43,536"],
        ]
    )
    metrics = (*["energy_consumption"] * 3, "scope1_2_market")
    labels = [row["text"] for row in amd["cells"] if row["col"] == 0 and row["row"]]
    canned(monkeypatch, ROWS(rows=[
        {"row": n, "label": label, "metric": metric, "unit": "", "boundary": "ghg_protocol"}
        for n, (label, metric) in enumerate(zip(labels, metrics, strict=True), start=1)
    ]))  # fmt: skip
    found = mapper.extract(mapper.MAPPER, "r", [amd], SCHEMA, stats := Counter())
    assert [(o.metric, o.value) for o in found] == [
        ("energy_consumption", 124), ("energy_consumption", 108),
    ]  # fmt: skip
    assert stats["rejected_part_of_energy"] == 2 and stats["rejected_other_method"] == 1
    assert not mapper.part_of_energy("Total direct and indirect energy consumption")


def test_a_cell_read_with_two_pieces_of_a_table_counts_once(monkeypatch) -> None:
    piece = table([["", "2024", "2025"], ["Scope 1 (t)", "11", "12"]])
    for n, cell in enumerate(piece["cells"]):
        cell["bbox"] = [10.0 * n, 0.0, 10.0 * n + 5, 5.0]
    row = {
        "row": 1,
        "label": "Scope 1 (t)",
        "metric": "scope1",
        "unit": "t",
        "boundary": "ghg_protocol",
    }
    canned(monkeypatch, ROWS(rows=[row]))
    other = piece | {"element_id": "#/tables/99"}  # the same rows, read with a lower piece
    assert len(mapper.extract(mapper.MAPPER, "r", [piece, other], SCHEMA)) == 2


def test_a_number_of_women_taken_for_their_share_gives_way_to_the_computed_one(monkeypatch) -> None:
    amd = table(
        [["Headcount", "2024", "2025"], ["Male", "21,737", "24,105"], ["Female", "6,605", "7,253"]]
    )
    for cell in amd["cells"]:
        cell["bbox"] = [100.0 * cell["col"], 20.0 * cell["row"], 100.0 * cell["col"] + 50, 0.0]
    row = {"row": 2, "label": "Female", "metric": "women_workforce_share", "unit": "",
           "boundary": "ghg_protocol"}  # fmt: skip
    canned(monkeypatch, ROWS(rows=[row]))
    found = mapper.extract(mapper.MAPPER, "r", [amd | {"section_path": ["Workforce"]}], SCHEMA)
    assert [(o.value, o.unit) for o in found] == [(23.3, "%"), (23.1, "%")]


def test_of_two_rows_the_one_in_the_metrics_unit_is_read(monkeypatch) -> None:
    equinix = table(
        [
            ["Metric", "Units", "2023", "2024"],
            ["Electricity Consumption", "GWh", "8,170", "8,560"],
            ["Renewable Energy", "GWh", "7,850", "8,230"],
            ["% Renewable Energy 5", "%", "96%", "97%"],
        ]
    )  # the model took both rows for the share in one run of many (Equinix FY2024)
    fields = {"metric": "renewable_electricity_share", "boundary": "ghg_protocol"}
    canned(monkeypatch, ROWS(rows=[
        fields | {"row": 2, "label": "Renewable Energy", "unit": "GWh"},
        fields | {"row": 3, "label": "% Renewable Energy 5", "unit": "%"},
    ]))  # fmt: skip
    found = mapper.extract(mapper.MAPPER, "r", [equinix], SCHEMA)
    assert [(o.row, o.value, o.unit) for o in found] == [(3, 96, "%"), (3, 97, "%")]


def test_a_renewable_share_of_all_energy_is_not_one_of_electricity() -> None:
    all_energy = [
        ["", "2022", "2023"],
        ["Energy consumption (gigajoules)", "92", "90"],
        ["Energy consumed that is renewable energy (%)", "30.6", "35.0"],
        ["Energy consumed that was supplied from grid electricity (%)", "40", "38"],
    ]
    nestle = "Energy consumed that is renewable energy (%)"
    assert mapper.share_of_all_energy(*share_row(all_energy, nestle))
    electricity = [
        ["Metric", "2022", "2023"],
        ["Electricity Consumption", "7,750", "8,170"],
        ["Renewable Energy", "7,430", "7,850"],
        ["% Renewable Energy", "96%", "96%"],
        ["Energy Intensity", "1.077", "1.007"],
    ]
    assert not mapper.share_of_all_energy(*share_row(electricity, "% Renewable Energy"))
    named = [
        ["", "2024", "2025"],
        ["Total energy used", "800", "821"],
        ["Renewable electricity percentage", "76", "100"],
    ]
    assert not mapper.share_of_all_energy(*share_row(named, "Renewable electricity percentage"))


def test_an_electricity_row_is_not_all_the_energy_used() -> None:
    assert mapper.part_of_energy("Electricity Consumption")
    assert not mapper.part_of_energy("Total energy consumption")
    assert not mapper.part_of_energy("Energy use (electricity and fuels)")


def test_a_mapped_cell_with_digits_but_no_single_value_is_counted(monkeypatch) -> None:
    merged = table(
        [
            ["GHG emissions", "Unit", "2023", "2024", "2025"],
            ["Scope 1", "tCO 2 e", "409,814 141,772", "–", "86,100"],
        ]
    )  # two values merged into one cell by the parser (T47); a dash is an empty cell
    answer = ROWS(
        rows=[{"row": 1, "label": "Scope 1", "metric": "scope1", "unit": "tCO2e",
               "boundary": "ghg_protocol"}]
    )  # fmt: skip
    canned(monkeypatch, answer)
    stats: Counter = Counter()
    found = mapper.extract(mapper.MAPPER, "r", [merged], SCHEMA, stats)
    assert [(o.fiscal_year, o.value) for o in found] == [(2025, 86100)]
    assert stats["cells_not_read"] == 1


def test_the_model_can_be_chosen_per_run(monkeypatch: pytest.MonkeyPatch) -> None:
    models: list[str] = []

    def fake_ask(prompt, output, config):
        models.append(config["model"])
        return ROWS(rows=[])

    monkeypatch.setattr(llm, "ask", fake_ask)
    mapper.extract(mapper.MAPPER, "r", [ALPHABET_LIKE], SCHEMA)
    mapper.extract(mapper.MAPPER, "r", [ALPHABET_LIKE], SCHEMA, model="qwen3:4b-instruct")
    assert models == [llm.model_config()["model"], "qwen3:4b-instruct"]


def test_tables_read_in_parallel_give_the_same_observations(monkeypatch) -> None:
    answer = ROWS(rows=[{"row": 2, "label": "Scope 1", "metric": "scope1", "unit": "tCO2e",
                         "boundary": "ghg_protocol"}])  # fmt: skip
    canned(monkeypatch, answer)
    tables = [ALPHABET_LIKE | {"page": page} for page in (90, 91, 92)]

    def run(workers: str) -> list:
        monkeypatch.setenv("ESG_LLM_PARALLEL_CALLS", workers)
        stats: Counter = Counter()
        found = mapper.extract(mapper.MAPPER, "r", tables, SCHEMA, stats)
        assert stats["llm_calls"] == 3
        return [(o.page, o.fiscal_year, o.value_std) for o in found]

    assert run("1") == run("3") and len(run("1")) == 6


def test_the_kpi_stage_asks_its_tables_at_once_with_its_timeout(monkeypatch, tmp_path) -> None:
    params = tmp_path / "params.yaml"
    params.write_text("llm_calls:\n  kpi: {parallel: 3, timeout_s: 120}\n", encoding="utf-8")
    monkeypatch.setattr(llm.paths, "PARAMS", params)
    monkeypatch.delenv("ESG_LLM_PARALLEL_CALLS")  # conftest's one-at-a-time override
    together = threading.Barrier(3, timeout=5)  # passes only if three calls wait at once
    timeouts = []

    def fake_ask(prompt, output, config):
        timeouts.append(config["timeout"])
        together.wait()
        return ROWS(rows=[])

    monkeypatch.setattr(llm, "ask", fake_ask)
    tables = [ALPHABET_LIKE | {"page": page} for page in (90, 91, 92)]
    mapper.extract(mapper.MAPPER, "r", tables, SCHEMA)
    assert timeouts == [120, 120, 120]


def test_a_value_glued_to_its_footnote_is_read_as_the_pdf_sets_it(monkeypatch) -> None:
    from esg.extraction import pdf_tables

    glued = table(
        [["GHG emissions", "Unit", "2022", "2023"], ["Scope 1", "Million tonnes", "3.271", "3.16"]]
    )
    pdf_text = {"3.271": "3.27 1", "3.16": "3.16"}  # the PDF sets the "1" smaller and raised
    monkeypatch.setattr(pdf_tables, "cell_text", lambda path, page, box: pdf_text[cell_of(box)])
    cells = {tuple(c["bbox"]): c["text"] for c in glued["cells"]}

    def cell_of(box) -> str:
        return cells[tuple(box)]

    answer = ROWS(rows=[{"row": 1, "label": "Scope 1", "metric": "scope1", "unit": "",
                         "boundary": "ghg_protocol"}])  # fmt: skip
    monkeypatch.setattr(llm, "ask", lambda prompt, output, config: answer)
    monkeypatch.setattr(mapper, "pdf_of", lambda doc_id: Path("x.pdf"))
    stats: Counter = Counter()
    found = mapper.extract(mapper.MAPPER, "r", [glued], SCHEMA, stats, pdf_fallback=True)
    assert [(o.fiscal_year, o.value, o.footnote, o.value_std) for o in found] == [
        (2022, 3.27, "1", 3_270_000),
        (2023, 3.16, None, 3_160_000),
    ]  # and "Million tonnes" of Scope 1 is million tCO2e
    assert stats["cells_read_from_pdf"] == 1


def test_a_cell_the_pdf_reads_with_other_characters_is_kept(monkeypatch) -> None:
    from esg.extraction import pdf_tables

    cell = {"row": 1, "col": 2, "text": "3.271", "bbox": [1.0, 2.0, 3.0, 4.0]}
    monkeypatch.setattr(pdf_tables, "cell_text", lambda path, page, box: "3.27 1 305-1")
    stats: Counter = Counter()
    assert mapper.as_set(cell, {"page": 79}, Path("x.pdf"), stats) is cell  # a neighbour caught


def test_rows_under_a_second_header_read_by_their_own_section(monkeypatch) -> None:
    two = table([
        ["Energy", "Unit", "", "2023", "2024"],
        ["Total energy consumption", "MWh", "", "100", "110"],
        ["Emissions", "Unit", "2023", "", "2024"],  # a section whose years sit in other columns
        ["Scope 1", "MT CO2e", "8,653", "", "11,011"],
        ["Value chain", "Unit", "2023", "2024", "2023"],  # column groups: no readable header
        ["Total Scope 3", "Metric", "tons", "52,100", "58,700"],
    ])  # fmt: skip
    answer = ROWS(rows=[
        {"row": 1, "label": "Total energy consumption", "metric": "energy_consumption",
         "unit": "", "boundary": "ghg_protocol"},
        {"row": 3, "label": "Scope 1", "metric": "scope1", "unit": "",
         "boundary": "ghg_protocol"},
        {"row": 5, "label": "Total Scope 3", "metric": "scope3", "unit": "",
         "boundary": "ghg_protocol"},
        {"row": 2, "label": "Emissions", "metric": "scope1", "unit": "",
         "boundary": "company_specific"},  # a header row is no value row
    ])  # fmt: skip
    canned(monkeypatch, answer)
    stats: Counter = Counter()
    found = mapper.extract(mapper.MAPPER, "r", [two], SCHEMA, stats)
    assert [(o.metric, o.fiscal_year, o.value, o.unit) for o in found] == [
        ("energy_consumption", 2023, 100, "MWh"),
        ("energy_consumption", 2024, 110, "MWh"),
        ("scope1", 2023, 8653, "MT CO2e"),
        ("scope1", 2024, 11011, "MT CO2e"),
    ]
    assert stats["rejected_unread_section"] == 2  # the Scope 3 row and the header row


def test_a_unit_split_over_two_columns_is_read_whole() -> None:
    from esg.extraction.tables import layout, unit_text

    rows = [["Waste", "Unit", "", "2023", "2024"], ["Total", "Metric", "tons", "52,100", "1"]]
    grid = Grid.from_table(table(rows))
    assert unit_text(grid, layout(grid), 1) == "Metric tons"


def test_several_answers_to_one_table_keep_the_rows_most_give() -> None:
    def answer(*rows):
        return ROWS(rows=[{"row": r, "label": f"row {r}", "metric": m, "unit": "t",
                           "boundary": "ghg_protocol"} for r, m in rows])  # fmt: skip

    one = answer((3, "scope1"), (6, "scope2_market"))
    two = answer((3, "scope1"))
    three = answer((3, "scope1"), (6, "scope2_location"))
    kept = mapper.majority([one, two, three], ROWS)
    assert [(m.row, m.metric) for m in kept.rows] == [(3, "scope1")]  # row 6: no majority
    assert mapper.majority([one, None, one], ROWS).rows == one.rows  # 2 of 3
    assert mapper.majority([one, None, None], ROWS).rows == []  # one answer of three is no majority
    assert mapper.majority([None, None, None], ROWS) is None
    assert mapper.majority([two], ROWS) is two


def test_a_catalogued_report_without_its_pdf_fails_rather_than_losing_rebuilt_tables(
    tmp_path, monkeypatch
) -> None:
    from esg import paths

    monkeypatch.setattr(paths, "RAW", tmp_path)  # no PDF on disk
    with pytest.raises(FileNotFoundError, match="nvidia_fy2025_sr: its PDF is not on disk"):
        mapper.pdf_of("nvidia_fy2025_sr")
    assert mapper.pdf_of("acme_fy2024_x") is None  # not in the catalogue: nothing to rebuild from
    (tmp_path / "official").mkdir()
    (tmp_path / "official" / "nvidia_fy2025_sr.pdf").write_bytes(b"%PDF-")
    assert mapper.pdf_of("nvidia_fy2025_sr") == tmp_path / "official" / "nvidia_fy2025_sr.pdf"


def rows_read(monkeypatch, rows: list[list[str]], metric: str, unit: str = "") -> list:
    fields = {"metric": metric, "unit": unit, "boundary": "ghg_protocol"}
    answer = ROWS(rows=[fields | {"row": r, "label": row[0]} for r, row in enumerate(rows) if r])
    canned(monkeypatch, answer)
    return mapper.extract(mapper.MAPPER, "acme_fy2025_upload", [table(rows)], SCHEMA)


def test_an_injury_rate_is_read_on_one_basis(monkeypatch) -> None:
    head = ["Safety", "2024", "2025"]
    row = ["Recordable cases (per 200,000 work hours)", "0.03", "0.06"]
    amd = rows_read(monkeypatch, [head, row], "injury_rate")
    assert [(o.value_std, o.unit) for o in amd] == [(0.03, "per 200,000 work hours"),
                                                    (0.06, "per 200,000 work hours")]  # fmt: skip
    row = ["Injury rate per million hours worked", "1.21", "1.17"]
    nestle = rows_read(monkeypatch, [head, row], "injury_rate", "per million hours worked")
    assert [round(o.value_std, 3) for o in nestle] == [0.242, 0.234]
    equinix = rows_read(monkeypatch, [head, ["TRIR", "0.19", "0.39"]], "injury_rate")
    assert [o.value_std for o in equinix] == [0.19, 0.39]  # TRIR says its basis by its name
    unsaid = rows_read(monkeypatch, [head, ["Injury rate", "0.19", "0.39"]], "injury_rate")
    assert [o.value_std for o in unsaid] == [None, None]


def test_a_value_of_one_country_is_flagged(monkeypatch) -> None:
    head = ["Safety", "2024", "2025"]
    row = ["OSHA recordable incident rate (U.S.)", "0.01", "0.08"]
    us = rows_read(monkeypatch, [head, row], "injury_rate")
    assert {o.flags for o in us} == {("part_of_company",)}
    row = ["Global recordable incident rate, OSHA", "0.01", "0.08"]
    whole = rows_read(monkeypatch, [head, row], "injury_rate")
    assert {o.flags for o in whole} == {()}


def test_a_basis_written_in_the_label_is_the_unit_whatever_the_model_says(monkeypatch) -> None:
    row = ["Injury rate per million hours worked", "1.21", "1.17"]
    read = rows_read(monkeypatch, [["Safety", "2024", "2025"], row], "injury_rate", "Number")
    assert [round(o.value_std, 3) for o in read] == [0.242, 0.234]


def test_only_emissions_have_a_boundary_of_the_ghg_protocol(monkeypatch) -> None:
    rows = [{"row": 1, "label": "TRIR", "metric": "injury_rate", "unit": "",
             "boundary": "company_specific"}]  # fmt: skip
    canned(monkeypatch, ROWS(rows=rows))
    safety = table([["Safety", "2024", "2025"], ["TRIR", "0.19", "0.39"]])
    read = mapper.extract(mapper.MAPPER, "acme_fy2025_upload", [safety], SCHEMA)
    assert {o.boundary for o in read} == {"ghg_protocol"}


def test_a_year_with_a_note_beside_plain_years_is_a_year() -> None:
    def years(*header: str) -> dict:
        lay = layout(Grid.from_table(table([["", *header], ["Female", *("1" for _ in header)]])))
        return lay.years if lay else {}

    assert years("2019", "2020", "2021 52") == {1: 2019, 2: 2020, 3: 2021}  # AMD FY2021
    assert years("2021 52", "2020", "2019") == {1: 2021, 2: 2020, 3: 2019}
    assert years("2019", "2020", "2015 3") == {1: 2019, 2: 2020}  # out of order: a value
    assert years("2020", "2021 52") == {}  # one plain year heads nothing


@pytest.mark.parametrize(
    ("metric", "section", "label", "read"),
    [
        ("women_workforce_share", "Global Workforce Data", "Female", True),
        ("women_workforce_share", "Senior Management 55", "Female", False),  # AMD FY2021
        ("women_workforce_share", "Engineering", "Female", False),
        ("women_workforce_share", "Workforce", "New hires, women", False),
        ("injury_rate", "Safety", "Recordable injury and illness rate, TRIR", True),
        ("injury_rate", "Safety", "Recordable illness rate, OSHA", False),  # Nestlé
        ("injury_rate", "Safety", "Lost-time injury rate, OSHA", False),
        ("women_workforce_share", "Diversity", "Board of Directors", False),  # NVIDIA
    ],
)
def test_a_neighbouring_row_is_not_the_metric(monkeypatch, metric, section, label, read) -> None:
    fields = {"metric": metric, "unit": "%", "boundary": "ghg_protocol"}
    canned(monkeypatch, ROWS(rows=[fields | {"row": 1, "label": label}]))
    one = table([["", "2024", "2025"], [label, "24", "25"]]) | {"section_path": [section]}
    found = mapper.extract(mapper.MAPPER, "acme_fy2025_upload", [one], SCHEMA, stats := Counter())
    assert bool(found) == read
    assert stats["rejected_neighbour"] == (not read)


def test_scope_2_without_a_method_is_read_as_market_based(monkeypatch) -> None:
    """What most reports give when they give one figure; the model chose either from run to run
    (Amazon FY2021)."""
    fields = {"row": 1, "label": "Scope 2", "unit": "MT CO2e", "boundary": "ghg_protocol"}
    canned(monkeypatch, ROWS(rows=[fields | {"metric": "scope2_location"}]))
    one = table([["Emissions (MT CO2e)", "2024", "2025"], ["Scope 2", "280", "374"]])
    read = mapper.extract(mapper.MAPPER, "acme_fy2025_upload", [one], SCHEMA)
    assert {(o.metric, o.flags) for o in read} == {("scope2_market", ("method_not_stated",))}
    both = table([["Emissions (MT CO2e)", "2024", "2025"], ["Scope 2, market-based", "90", "80"],
                  ["Scope 2", "280", "374"]])  # fmt: skip
    rows = [fields | {"label": "Scope 2, market-based", "metric": "scope2_market"},
            fields | {"row": 2, "metric": "scope2_location"}]  # fmt: skip
    canned(monkeypatch, ROWS(rows=rows))
    read = mapper.extract(mapper.MAPPER, "acme_fy2025_upload", [both], SCHEMA)
    assert {o.metric for o in read if o.flags} == {"scope2_location"}  # beside a market-based row


# --- Where a report writes what a row is, differs from report to report (E40) -----------------


def one(row: int, label: str, metric: str, unit: str = "", **more) -> dict:
    return {"row": row, "label": label, "metric": metric, "unit": unit,
            "boundary": "ghg_protocol"} | more  # fmt: skip


def read(monkeypatch, element: dict, *rows: dict, stats: Counter | None = None) -> list:
    canned(monkeypatch, ROWS(rows=list(rows)))
    found = mapper.extract(mapper.MAPPER, "r", [element], SCHEMA, stats)
    return [(o.metric, o.fiscal_year, o.value, o.unit, o.label) for o in found]


def test_a_rows_name_may_stand_after_the_name_of_its_group(monkeypatch) -> None:
    grouped = table(
        [
            ["Our environment", "", "Units", "2025", "2024"],
            ["GHG emissions", "Total Scope 1", "metric tons CO2e", "44", "84"],
            ["", "Carbon dioxide", "metric tons CO2e", "33", "51"],
            ["", "Total Scope 2, market based", "metric tons CO2e", "108", "111"],
        ]
    )
    stats: Counter = Counter()
    rows = [one(1, "Total Scope 1", "scope1", "metric tons CO2e"),
            one(3, "Total Scope 2, market based", "scope2_market", "metric tons CO2e"),
            one(2, "Methane", "scope3", "metric tons CO2e")]  # fmt: skip
    found = read(monkeypatch, grouped, *rows, stats=stats)
    assert [f[:3] + f[4:] for f in found] == [
        ("scope1", 2025, 44, "Total Scope 1"), ("scope1", 2024, 84, "Total Scope 1"),
        ("scope2_market", 2025, 108, "Total Scope 2, market based"),
        ("scope2_market", 2024, 111, "Total Scope 2, market based"),
    ]  # fmt: skip
    assert stats["rejected_label"] == 1  # a label no cell of the row says


def test_a_row_belongs_to_the_last_group_named_before_it() -> None:
    grid = Grid.from_table(
        table([["", "", "2025", "2024"], ["Air", "NOx", "1", "2"], ["Energy", "Fuel", "3", "4"],
               ["", "Total", "5", "6"]])
    )  # fmt: skip
    lay = layout(grid)
    assert label_col(grid, lay, 3, "Total") == 1
    assert groups_of(grid, lay, 3, 1)[0] == "Energy"
    assert label_col(grid, lay, 3, "Water") is None


def with_text(rows: list[list[str]], *above: str) -> list[dict]:
    """A table and, right above it, what the page writes there."""
    element = table(rows) | {"bbox": [40.0, 100.0, 440.0, 300.0]}
    lines = [
        {"type": "text", "page": 90, "text": text, "bbox": [40.0, 60.0 + 15 * n, 300.0, 72.0 + 15 * n]}  # noqa: E501
        for n, text in enumerate(above)
    ]  # fmt: skip
    return [*lines, element]


@pytest.mark.parametrize(
    ("title", "quoted", "unit_std"),
    [
        ("Absolute gross emissions (metric tons of CO 2 equivalent [MTCO 2 e])", "MTCO2e", 10.0),
        ("GHG EMISSIONS (tCO 2 e)", "", 10.0),  # the model quoted none
        ("Emissions by type", "tCO2e", None),  # quoted, but the page does not write it
    ],
)
def test_a_unit_may_stand_above_the_table(monkeypatch, title, quoted, unit_std) -> None:
    prompts = canned(monkeypatch, ROWS(rows=[one(1, "Scope 1", "scope1", quoted)]))
    elements = with_text([["Type", "2024", "2025"], ["Scope 1", "10", "12"]], title)
    found = mapper.extract(mapper.MAPPER, "r", elements, SCHEMA)
    assert f"> {title}" in prompts[0]
    assert found[0].value_std == unit_std


def test_a_row_with_a_unit_of_its_own_takes_none_from_above(monkeypatch) -> None:
    rows = [["Type", "Unit", "2024", "2025"], ["Total energy use", "barrels", "10", "12"]]
    canned(monkeypatch, ROWS(rows=[one(1, "Total energy use", "energy_consumption", "MWh")]))
    found = mapper.extract(mapper.MAPPER, "r", with_text(rows, "Energy (MWh)"), SCHEMA)
    assert [o.unit for o in found] == [None, None]


def test_a_rate_per_100_employees_is_one_per_200000_hours(monkeypatch) -> None:
    rows = [
        ["Recordable case rate", "2024", "2025"],
        ["Goal", "0.20", "0.20"],
        ["Result", "0.19", "0.17"],
    ]
    canned(monkeypatch, ROWS(rows=[one(2, "Result", "injury_rate", "cases per 100 employees")]))
    elements = with_text(rows, "Safety and health (cases per 100 employees)")
    found = mapper.extract(mapper.MAPPER, "r", elements, SCHEMA)
    assert [(o.value_std, o.unit) for o in found] == [
        (0.19, "per 100 employees"),
        (0.17, "per 100 employees"),
    ]


def test_the_values_of_one_site_are_not_the_companys(monkeypatch) -> None:
    rows = table([["Scope 1 (tCO2e)", "2024", "2025"], ["Scope 1 (tCO2e)", "37", "27"]])
    stats: Counter = Counter()
    site = one(1, "Scope 1 (tCO2e)", "scope1", "tCO2e", covers="site_or_part")
    assert read(monkeypatch, rows, site, stats=stats) == []
    assert stats["rejected_part_of_company"] == 1
    canned(monkeypatch, ROWS(rows=[site | {"covers": "country_or_region"}]))
    found = mapper.extract(mapper.MAPPER, "r", [rows], SCHEMA)
    assert [o.flags for o in found] == [("part_of_company",)] * 2  # shown, and says so


def test_a_breakdown_without_a_total_is_not_the_metric(monkeypatch) -> None:
    parts = ["Purchased goods", "Capital goods", "Business travel"]
    rows = [["Scope 3 emissions (tCO2e)", "2024", "2025"], *([p, "10", "12"] for p in parts)]
    mapped = [one(n, p, "scope3", "tCO2e") for n, p in enumerate(parts, start=1)]
    stats: Counter = Counter()
    assert read(monkeypatch, table(rows), *mapped, stats=stats) == []
    assert stats["rejected_parts"] == 3
    total = [*rows, ["Total", "30", "36"]]
    found = read(monkeypatch, table(total), *mapped, one(4, "Total", "scope3", "tCO2e"))
    assert [f[2] for f in found] == [30, 36]


@pytest.mark.parametrize(
    ("label", "part"),
    [
        ("Natural gas (facilities)", True),
        ("Diesel", True),
        ("Purchased electricity", True),
        ("Total energy use", False),
        ("Energy consumption, fuels and electricity", False),
        ("Fuel and electricity consumption", False),
    ],
)
def test_one_fuel_is_not_the_energy_used(label: str, part: bool) -> None:
    assert mapper.part_of_energy(label) is part
