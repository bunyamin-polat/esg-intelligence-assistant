import json
from dataclasses import asdict
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from esg.extraction.checks import check
from esg.extraction.records import Observation
from esg.extraction.schema import load_schema
from esg.storage.build_db import build

APP = str(Path(__file__).resolve().parents[1] / "app" / "report.py")


def kpi(
    metric: str, year: int, value: float, row: int, combined_with: tuple[str, ...] = ()
) -> Observation:
    return Observation(
        doc_id="nvidia_fy2025_sr",
        metric=metric,
        fiscal_year=year,
        value=value,
        unit="MT CO2e",
        value_std=value,
        page=29,
        element_id="#/tables/3",
        row=row,
        col=2026 - year,
        bbox=(300.0, 120.0 + 20 * row, 340.0, 130.0 + 20 * row),
        cell_text=f"{value:,.0f}",
        label=metric,
        method="llm_mapper",
        footnote="1" if metric == "scope1" and year == 2025 else None,
        combined_with=combined_with,
    )


def entity(label: str, name: str, source: str, **fields) -> dict:
    mention = {"element_id": "#/texts/1", "page": 5, "start": 0, "end": len(name), "text": name}
    return {
        "doc_id": "nvidia_fy2025_sr",
        "label": label,
        "name": name,
        "aliases": [],
        "pages": [5],
        "mentions": [mention | {"label": label}],
        "description": "",
        "source": source,
        "url": "",
        "description_page": None,
    } | fields


ENTITIES = [
    entity("person", "Jensen Huang", "wikipedia", description="Jensen Huang is a businessman.",
           url="https://en.wikipedia.org/wiki/Jensen_Huang"),
    entity("initiative", "Responsible Business Alliance", "report", aliases=["RBA"],
           description="The RBA is an industry coalition.", description_page=26, pages=[5, 26]),
    entity("location", "Yokneam", "none"),
]  # fmt: skip


@pytest.fixture
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    kpi_dir = tmp_path / "kpi"
    kpi_dir.mkdir()
    found = check(
        [
            kpi("scope1", 2025, 12952, 3),
            kpi("scope1", 2024, 11896, 3),
            kpi("scope3", 2025, 6912577, 7),
            kpi("scope3_cat2", 2025, 570175, 9, combined_with=("scope3_cat11",)),
            kpi("scope1_2_market", 2025, 20000, 5),
        ],
        load_schema(),
    )
    lines = "".join(json.dumps(asdict(o)) + "\n" for o in found)
    (kpi_dir / "nvidia_fy2025_sr.jsonl").write_text(lines, encoding="utf-8")
    entities_dir = tmp_path / "entities"
    entities_dir.mkdir()
    lines = "".join(json.dumps(e) + "\n" for e in ENTITIES)
    (entities_dir / "nvidia_fy2025_sr.jsonl").write_text(lines, encoding="utf-8")
    path = tmp_path / "esg.db"
    build(path, kpi_dir, entities_dir)
    monkeypatch.setenv("ESG_DB", str(path))
    return path


def test_without_a_database_the_app_says_how_to_build_it(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ESG_DB", str(tmp_path / "missing.db"))
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert "make pipeline" in at.info[0].value


def test_shows_the_kpis_and_the_source_of_the_selected_one(db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    table = at.dataframe[0]  # the KPI tab; the entity table is [1]
    assert list(table.value["Metric"]) == [
        "Scope 1 emissions",
        "Scope 1 emissions",
        "Scope 3 emissions",
        "Scope 3 category 2: Capital goods",
    ]
    assert list(table.value["Value"]) == ["12,952", "11,896", "6,912,577", "570,175"]
    details = " ".join(m.value for m in at.markdown)
    assert "12,952 MT CO2e" in details and "row “scope1”" in details
    assert any("footnote marker 1" in c.value for c in at.caption)


def test_check_values_are_hidden_until_asked_for(db: Path) -> None:
    check = "Scope 1 and 2 emissions, market-based (check)"
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert check not in list(at.dataframe[0].value["Metric"])
    at.sidebar.toggle[1].set_value(True).run()
    assert check in list(at.dataframe[0].value["Metric"])


def test_a_value_covering_several_metrics_counts_as_a_warning(db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.sidebar.toggle[0].set_value(True).run()  # only values with a warning
    table = at.dataframe[0]  # the KPI tab; the entity table is [1]
    assert list(table.value["Metric"]) == ["Scope 3 category 2: Capital goods"]
    assert "Reported together with Scope 3 category 11" in table.value["Warning"][0]


def test_filters_by_year(db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.sidebar.multiselect[1].set_value([2024]).run()
    assert list(at.dataframe[0].value["Year"]) == [2024]


def test_lists_the_entities_with_their_definitions_and_sources(db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    table = at.dataframe[1].value
    assert list(table["Entity"]) == [
        "Responsible Business Alliance (RBA)",
        "Yokneam",
        "Jensen Huang",
    ]  # by label, then name
    assert list(table["Source"]) == ["report", "none", "wikipedia"]
    shown = " ".join(m.value for m in at.markdown)
    assert "The RBA is an industry coalition." in shown
    assert any("written from the report's own text, page 26" in c.value for c in at.caption)
    assert any("not checked by a person" in c.value for c in at.caption)


def test_filters_entities_by_label(db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30).run()
    labels = next(m for m in at.multiselect if m.label == "Labels")
    labels.set_value(["person"]).run()
    assert list(at.dataframe[1].value["Entity"]) == ["Jensen Huang"]
    assert any("[link](https://en.wikipedia.org/wiki/Jensen_Huang)" in c.value for c in at.caption)
