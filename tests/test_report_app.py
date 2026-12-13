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


def entity(label: str, name: str, **fields) -> dict:
    mention = {"element_id": "#/texts/1", "page": 5, "start": 0, "end": len(name), "text": name}
    return {
        "doc_id": "nvidia_fy2025_sr",
        "label": label,
        "name": name,
        "aliases": [],
        "pages": [5],
        "mentions": [mention | {"label": label}],
        "context": "",
    } | fields


ENTITIES = [
    entity("person", "Jensen Huang"),
    entity(
        "organization",
        "Responsible Business Alliance",
        aliases=["RBA"],
        pages=[5, 26],
        context="industry coalition NVIDIA is a member of",
    ),  # fmt: skip
    entity("location", "Yokneam"),
]


SUMMARY = {
    "doc_id": "nvidia_fy2025_sr",
    "method": "map_reduce",
    "topics": [
        {
            "topic": "climate",
            "title": "Climate and emissions",
            "state": [
                {"text": "Scope 1 was 12,952 MT CO2e in FY25.", "pages": [29], "unverified": []},
                {"text": "Emissions fell 9% in FY25.", "pages": [11, 29], "unverified": ["9"]},
            ],
            "targets": [{"text": "Halve scope 1 and 2 by FY30.", "pages": [12], "unverified": []}],
        }
    ],
    "targets": [
        {"topic": "climate", "goal": "Reduce absolute scope 1 and 2 emissions 50%",
         "target_value": "50%", "base_year": "FY23", "target_year": "FY30", "status": "new",
         "progress": "", "pages": [12], "unverified": []}
    ],
}  # fmt: skip


def make_db(tmp_path: Path, entities: list[dict] = ENTITIES, summary: dict | None = None) -> Path:
    kpi_dir = tmp_path / "kpi"
    kpi_dir.mkdir()
    found = check(
        [
            kpi("scope1", 2025, 12952, 3),
            kpi("scope1", 2024, 11896, 3),
            kpi("scope3", 2025, 6912577, 7),
            kpi("scope2_location", 2025, 570175, 9, combined_with=("scope2_market",)),
            kpi("scope1_2_market", 2025, 20000, 5),
        ],
        load_schema(),
    )
    lines = "".join(json.dumps(asdict(o)) + "\n" for o in found)
    (kpi_dir / "nvidia_fy2025_sr.jsonl").write_text(lines, encoding="utf-8")
    entities_dir = tmp_path / "entities"
    entities_dir.mkdir()
    lines = "".join(json.dumps(e) + "\n" for e in entities)
    (entities_dir / "nvidia_fy2025_sr.jsonl").write_text(lines, encoding="utf-8")
    summaries_dir = tmp_path / "summaries"
    summaries_dir.mkdir()
    if summary:
        (summaries_dir / "nvidia_fy2025_sr.json").write_text(json.dumps(summary))
        meta = {"method": "map_reduce", "model": "openrouter:qwen/qwen3.8-27b"}
        (summaries_dir / "nvidia_fy2025_sr.meta.json").write_text(json.dumps(meta))
    path = tmp_path / "esg.db"
    build(path, kpi_dir, entities_dir, summaries_dir)
    return path


@pytest.fixture
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = make_db(tmp_path)  # no summary: the summary tab only says how to build one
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
        "Scope 2 emissions, location-based",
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
    assert list(table.value["Metric"]) == ["Scope 2 emissions, location-based"]
    assert "Reported together with Scope 2 emissions, market-based" in table.value["Warning"][0]


def test_filters_by_year(db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.sidebar.multiselect[1].set_value([2024]).run()
    assert list(at.dataframe[0].value["Year"]) == [2024]


def test_lists_the_entities_by_group_with_their_pages(db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    table = at.dataframe[1].value
    assert list(table["Entity"]) == [
        "Responsible Business Alliance (RBA)",
        "Jensen Huang",
        "Yokneam",
    ]  # organizations, then people, then places
    assert list(table["Group"]) == ["Organizations and initiatives", "People and roles", "Places"]
    assert list(table["Pages"]) == ["5, 26", "5", "5"]
    assert table["Context"][0] == "industry coalition NVIDIA is a member of"
    assert "industry coalition NVIDIA is a member of" in " ".join(m.value for m in at.markdown)


def test_shows_one_group(db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30).run()
    group = next(r for r in at.radio if r.label == "Group")
    assert group.options == [
        "All (3)",
        "Organizations and initiatives (1)",
        "People and roles (1)",
        "Places (1)",
    ]  # groups without entities are left out
    group.set_value("People and roles").run()
    assert list(at.dataframe[1].value["Entity"]) == ["Jensen Huang"]


def test_the_summary_shows_kpis_bullets_with_pages_targets_and_standards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entities = [*ENTITIES, entity("standard", "GRI Standards")]
    monkeypatch.setenv("ESG_DB", str(make_db(tmp_path, entities, SUMMARY)))
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    glance, targets = at.dataframe[0].value, at.dataframe[1].value  # KPIs are [2], entities [3]
    assert list(glance["Metric"]) == [
        "Scope 1 emissions",
        "Scope 3 emissions",
        "Scope 2 emissions, location-based",
    ]  # the report's own year only, KPIs only
    assert list(targets["By"]) == ["FY30"] and list(targets["Status"]) == ["New"]
    text = " ".join(m.value for m in at.markdown)
    assert "Scope 1 was 12,952 MT CO2e in FY25. *(p. 29)*" in text
    assert "*(pp. 11, 29)* ⚠ *9 not found on the cited page*" in text
    assert "Halve scope 1 and 2 by FY30." in text and "GRI Standards" in text
    assert any("Not covered by the report: Energy, Water" in c.value for c in at.caption)
