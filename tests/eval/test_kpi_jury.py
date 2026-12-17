"""Unit tests for the independent three-model KPI jury builder (no network calls)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from esg.eval import kpi_jury
from esg.eval.kpi import load_gold
from esg.extraction.schema import load_schema

SCHEMA = load_schema()
JURORS = ("openrouter:openai/j1", "openrouter:google/j2", "openrouter:anthropic/j3")

SAMPLE_ELEMENTS = [
    {
        "type": "table",
        "page": 100,
        "element_id": "#/tables/10",
        "section_path": ["Environmental Performance Indicators"],
        "text": (
            "| Metric | 2024 | 2025 |\n"
            "| --- | --- | --- |\n"
            "| Scope 1 Emissions (mtCO2e) | 12,419 | 13,586 |\n"
            "| Total Absolute Energy Use (GWh) | 264 | 299 |\n"
            "| % Renewable Electricity | 50% | 58% |\n"
        ),
        "cells": [
            {"text": "12,419"},
            {"text": "13,586"},
            {"text": "264"},
            {"text": "299"},
            {"text": "50%"},
            {"text": "58%¹"},
        ],
    },
    {
        "type": "text",
        "page": 100,
        "text": "Footnote 1: Scope 1 follows GHG Protocol.",
    },
]


def _obs(metric: str, year: int, value: float, unit: str, label: str = "Row") -> SimpleNamespace:
    return SimpleNamespace(
        metric=metric,
        fiscal_year=year,
        value=value,
        unit=unit,
        label=label,
        cell_text=f"{value:g}",
    )


def test_table_numbers_extracts_cells_including_superscripts() -> None:
    nums = kpi_jury.table_numbers([SAMPLE_ELEMENTS[0]])
    for expected in (12419.0, 13586.0, 264.0, 299.0, 50.0, 58.0):
        assert expected in nums


def test_validate_reply_rejects_unprinted_values_and_bad_units() -> None:
    reply = SimpleNamespace(
        observations=[
            _obs("scope1", 2025, 13586, "mtCO2e", "Scope 1 Emissions"),
            _obs("scope1", 2024, 99999, "mtCO2e", "Hallucinated"),  # not in table
            _obs("energy_consumption", 2025, 299, "widgets", "Bad unit"),
            _obs("scope1", 2025, 13586, "mtCO2e", "Duplicate"),
        ]
    )
    nums = kpi_jury.table_numbers([SAMPLE_ELEMENTS[0]])
    kept, rejected = kpi_jury.validate_reply(reply, JURORS[0], 100, nums, SCHEMA)
    assert len(kept) == 1
    assert (kept[0].metric, kept[0].fiscal_year, kept[0].value_std) == ("scope1", 2025, 13586.0)
    assert len(rejected) == 3


def test_agree_matches_across_unit_spellings_and_requires_two_votes() -> None:
    nums = kpi_jury.table_numbers([SAMPLE_ELEMENTS[0]])
    j1 = kpi_jury.validate_reply(
        SimpleNamespace(
            observations=[
                _obs("scope1", 2025, 13586, "mtCO2e", "Scope 1"),
                _obs("energy_consumption", 2025, 299, "GWh", "Energy"),
                _obs("renewable_electricity_share", 2025, 58, "%", "Renewable"),
            ]
        ),
        JURORS[0],
        100,
        nums,
        SCHEMA,
    )[0]
    j2 = kpi_jury.validate_reply(
        SimpleNamespace(
            observations=[
                _obs("scope1", 2025, 13586, "tCO2e", "Scope 1 Emissions"),  # same std unit
                _obs("energy_consumption", 2025, 299, "GWh", "Total Energy"),
            ]
        ),
        JURORS[1],
        100,
        nums,
        SCHEMA,
    )[0]
    j3 = kpi_jury.validate_reply(
        SimpleNamespace(
            observations=[
                _obs("scope1", 2025, 13586, "MT CO2e", "Scope 1"),
                _obs("energy_consumption", 2024, 264, "GWh", "Only 1 juror"),
            ]
        ),
        JURORS[2],
        100,
        nums,
        SCHEMA,
    )[0]

    consensus = kpi_jury.agree({JURORS[0]: j1, JURORS[1]: j2, JURORS[2]: j3}, jurors=JURORS)
    kept = {(c.metric, c.fiscal_year): (c.kept.value_std, c.votes) for c in consensus if c.kept}
    assert kept == {
        ("scope1", 2025): (13586.0, 3),
        ("energy_consumption", 2025): (299000.0, 2),
    }
    dropped = {(c.metric, c.fiscal_year) for c in consensus if c.kept is None}
    assert dropped == {("renewable_electricity_share", 2025), ("energy_consumption", 2024)}


def test_run_jury_writes_schema_valid_gold_file_loadable_by_eval(tmp_path) -> None:
    replies_by_juror = {
        JURORS[0]: SimpleNamespace(
            observations=[
                _obs("scope1", 2025, 13586, "mtCO2e", "Scope 1 Emissions"),
                _obs("renewable_electricity_share", 2025, 58, "%", "% Renewable"),
            ]
        ),
        JURORS[1]: SimpleNamespace(
            observations=[
                _obs("scope1", 2025, 13586, "tCO2e", "Scope 1"),
                _obs("renewable_electricity_share", 2025, 58, "%", "% Renewable"),
            ]
        ),
        JURORS[2]: SimpleNamespace(
            observations=[
                _obs("scope1", 2025, 13586, "mtCO2e", "Scope 1"),
            ]
        ),
    }

    def fake_ask(prompt: str, output: type, config: dict) -> SimpleNamespace:
        assert "13,586" in prompt
        assert "GHG Protocol" in prompt
        return replies_by_juror[config["model"]]

    consensus, rejected = kpi_jury.run_jury(
        "demo_fy2025_sr",
        [100],
        SAMPLE_ELEMENTS,
        SCHEMA,
        jurors=JURORS,
        ask_fn=fake_ask,
        workers=1,
    )
    assert rejected == []
    gold_dict = kpi_jury.to_gold_dict(
        "demo_fy2025_sr", [100], consensus, jurors=JURORS, today="2026-12-14"
    )
    md = kpi_jury.audit_markdown(
        "demo_fy2025_sr", [100], consensus, rejected, jurors=JURORS, today="2026-12-14"
    )
    yaml_path, md_path = kpi_jury.write_outputs("demo_fy2025_sr", gold_dict, md, out_dir=tmp_path)

    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    assert raw["doc_id"] == "demo_fy2025_sr"
    assert raw["status"] == "verified"
    assert raw["split"] == "test"
    assert raw["pages"] == [100]
    assert "kept (3/3)" in md_path.read_text(encoding="utf-8")

    loaded = load_gold("demo_fy2025_sr", SCHEMA, gold_dir=tmp_path)
    assert loaded.facts == {
        ("scope1", 2025): pytest.approx(13586.0),
        ("renewable_electricity_share", 2025): pytest.approx(58.0),
    }
    assert loaded.pages == frozenset({100})


def test_an_image_jury_sees_the_page_and_is_checked_against_the_text_layer(monkeypatch) -> None:
    monkeypatch.setattr(kpi_jury, "page_image", lambda pdf, page: "data:image/png;base64,AAAA")
    # the PDF's own text layer, scrambled as it often is, still prints every number
    monkeypatch.setattr(kpi_jury, "page_text", lambda pdf, page: "Scope 1 2024 2025 13,586 12,419")
    seen = []

    def fake_ask(prompt, output, config):
        seen.append(prompt)
        return SimpleNamespace(observations=[
            _obs("scope1", 2025, 13586, "mtCO2e", "Scope 1"),
            _obs("scope1", 2024, 99999, "mtCO2e", "Scope 1"),  # not on the page
        ])  # fmt: skip

    consensus, rejected = kpi_jury.run_jury(
        "demo_fy2025_sr", [100], [], SCHEMA, jurors=JURORS, ask_fn=fake_ask, workers=1,
        source="image", pdf_path=Path("demo.pdf"),
    )  # fmt: skip
    message = seen[0][0]
    assert message.content[1]["image_url"]["url"].startswith("data:image/png")
    assert "image of the page" in message.content[0]["text"]  # no Docling tables in the prompt
    assert [c.fiscal_year for c in consensus if c.kept] == [2025]
    assert any("99999 not printed" in r for r in rejected)
    gold = kpi_jury.to_gold_dict("demo_fy2025_sr", [100], consensus, jurors=JURORS, source="image")
    assert "image of each page" in gold["verified_by"]


def test_the_text_layer_numbers_drop_thousands_separators() -> None:
    assert kpi_jury.text_layer_numbers("Scope 1 13,586 and 58% of 2,079,000.5") == [
        1.0, 13586.0, 58.0, 2079000.5,
    ]  # fmt: skip
