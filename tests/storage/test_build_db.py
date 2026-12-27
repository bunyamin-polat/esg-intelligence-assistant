import json
import sqlite3
from dataclasses import asdict
from pathlib import Path

import pytest

from esg.extraction.records import Observation
from esg.ingestion.manifest import load_reports
from esg.storage.build_db import build, target_status


def test_builds_documents_and_observations_with_schema_names(tmp_path: Path) -> None:
    kpi_dir = tmp_path / "kpi"
    kpi_dir.mkdir()
    record = asdict(
        Observation(
            doc_id="nvidia_fy2025_sr",
            metric="scope2_location",
            fiscal_year=2025,
            value=570175,
            unit="MT CO2e",
            value_std=570175,
            page=29,
            element_id="#/tables/3",
            row=9,
            col=1,
            bbox=(40.0, 300.0, 120.0, 312.0),
            cell_text="570,175",
            label="Scope 2 (location-based)",
            method="llm_mapper",
            combined_with=("scope2_market",),
            flags=("large_change",),
        )
    )
    (kpi_dir / "nvidia_fy2025_sr.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    db = tmp_path / "db" / "esg.db"

    counts = build(db, kpi_dir, tmp_path / "no_entities", tmp_path / "no_summaries")
    assert counts == {
        "documents": len(load_reports()),
        "metric_observations": 1,
        "entities": 0,
        "summaries": 0,
    }
    with sqlite3.connect(db) as con:
        con.row_factory = sqlite3.Row
        obs = con.execute("SELECT * FROM metric_observations").fetchone()
        doc = con.execute("SELECT * FROM documents WHERE doc_id = ?", (obs["doc_id"],)).fetchone()
    assert obs["metric_name"] == "Scope 2 emissions, location-based" and obs["topic"] == "climate"
    assert obs["role"] == "check"  # read beside the KPIs, never shown (D152)
    assert (obs["value_std"], obs["unit_std"]) == (570175, "tCO2e")
    assert json.loads(obs["bbox"]) == [40.0, 300.0, 120.0, 312.0]
    assert json.loads(obs["flags"]) == ["large_change"]
    assert json.loads(obs["combined_with"]) == ["scope2_market"]
    assert (doc["company"], doc["coverage_fiscal_year"]) == ("nvidia", 2025)
    assert not db.with_name("esg.db.part").exists()


def test_a_rebuild_replaces_the_old_database(tmp_path: Path) -> None:
    db = tmp_path / "esg.db"
    build(db, tmp_path)  # no KPI files yet
    build(db, tmp_path)
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT COUNT(*) FROM metric_observations").fetchone()[0] == 0


def test_entities_and_their_mentions_are_loaded(tmp_path: Path) -> None:
    entities_dir = tmp_path / "entities"
    entities_dir.mkdir()
    entity = {
        "doc_id": "nvidia_fy2025_sr",
        "label": "organization",
        "name": "Responsible Business Alliance",
        "aliases": ["RBA"],
        "context": "industry coalition NVIDIA is a member of",
        "pages": [3, 5],
        "mentions": [
            {
                "element_id": "#/texts/1",
                "page": 3,
                "start": 14,
                "end": 43,
                "text": "x",
                "label": "i",
            },
            {
                "element_id": "#/texts/2",
                "page": 5,
                "start": 2,
                "end": 5,
                "text": "RBA",
                "label": "i",
            },
        ],
    }
    (entities_dir / "nvidia_fy2025_sr.jsonl").write_text(json.dumps(entity) + "\n")
    (entities_dir / "nvidia_fy2025_sr.meta.json").write_text("{}")  # not an entity file
    db = tmp_path / "esg.db"
    assert build(db, tmp_path / "kpi", entities_dir)["entities"] == 1
    with sqlite3.connect(db) as con:
        row = con.execute("SELECT name, aliases, pages, n_mentions FROM entities").fetchone()
        context = con.execute("SELECT context FROM entities").fetchone()[0]
        spans = con.execute('SELECT page, start, "end" FROM entity_mentions').fetchall()
    assert row == ("Responsible Business Alliance", '["RBA"]', "[3, 5]", 2)
    assert context == "industry coalition NVIDIA is a member of"
    assert spans == [(3, 14, 43), (5, 2, 5)]


def test_a_summary_its_bullets_and_targets_are_loaded(tmp_path: Path, summaries_dir) -> None:
    db = tmp_path / "esg.db"
    counts = build(db, tmp_path / "kpi", tmp_path / "entities", summaries_dir)
    assert counts["summaries"] == 1
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT method, model FROM summaries").fetchone() == (
            "map_reduce",
            "openrouter:qwen/qwen3.8-27b",
        )
        bullets = con.execute("SELECT topic, kind, pages FROM summary_bullets ORDER BY id")
        assert bullets.fetchall() == [("climate", "state", "[29]"), ("climate", "target", "[12]")]
        target = con.execute("SELECT goal, target_year, status FROM targets").fetchone()
    assert target == ("Reduce absolute scope 1 and 2 emissions 50%", "FY30", "new")


def test_values_of_a_metric_the_schema_dropped_are_skipped(tmp_path: Path, capsys) -> None:
    kpi_dir = tmp_path / "kpi"
    kpi_dir.mkdir()
    old = {"doc_id": "nvidia_fy2025_sr", "metric": "scope3_cat6"}  # written before D102
    (kpi_dir / "nvidia_fy2025_sr.jsonl").write_text(json.dumps(old) + "\n", encoding="utf-8")
    counts = build(
        tmp_path / "esg.db", kpi_dir, tmp_path / "no_entities", tmp_path / "no_summaries"
    )
    assert counts["metric_observations"] == 0
    assert "skipped 1 values" in capsys.readouterr().err


def test_a_report_keeps_the_note_on_why_it_has_no_kpis(tmp_path: Path) -> None:
    (tmp_path / "amd_fy2025_crr.meta.json").write_text(json.dumps({"note": "No KPIs read"}))
    (tmp_path / "nvidia_fy2025_sr.meta.json").write_text(json.dumps({"n_observations": 4}))
    db = tmp_path / "esg.db"
    build(db, tmp_path)
    with sqlite3.connect(db) as con:
        notes = dict(con.execute("SELECT doc_id, kpi_note FROM documents"))
    assert notes["amd_fy2025_crr"] == "No KPIs read" and notes["nvidia_fy2025_sr"] is None


@pytest.mark.parametrize(
    ("deadline", "status", "kept"),
    [
        ("2030", "not_met", "not_stated"),  # five years to go: short of it, not missed
        ("FY30", "not_met", "not_stated"),
        ("CY2030", "not_met", "not_stated"),
        ("2025", "not_met", "not_met"),
        ("FY24", "not_met", "not_met"),
        ("", "not_met", "not_met"),  # the report says so and names no year
        ("2030", "achieved", "achieved"),  # early
        ("2030", "on_track", "on_track"),
    ],
)
def test_no_target_is_missed_before_its_deadline(deadline: str, status: str, kept: str) -> None:
    assert target_status({"target_year": deadline, "status": status}, 2025) == kept
