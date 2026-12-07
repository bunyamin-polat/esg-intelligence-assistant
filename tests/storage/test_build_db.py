import json
import sqlite3
from dataclasses import asdict
from pathlib import Path

from esg.extraction.records import Observation
from esg.ingestion.manifest import load_manifest
from esg.storage.build_db import build


def test_builds_documents_and_observations_with_schema_names(tmp_path: Path) -> None:
    kpi_dir = tmp_path / "kpi"
    kpi_dir.mkdir()
    record = asdict(
        Observation(
            doc_id="nvidia_fy2025_sr",
            metric="scope3_cat2",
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
            label="Category 2: Capital goods",
            method="llm_mapper",
            combined_with=("scope3_cat11",),
            flags=("large_change",),
        )
    )
    (kpi_dir / "nvidia_fy2025_sr.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    db = tmp_path / "db" / "esg.db"

    counts = build(db, kpi_dir, tmp_path / "no_entities", tmp_path / "no_summaries")
    assert counts == {
        "documents": len(load_manifest()),
        "metric_observations": 1,
        "entities": 0,
        "summaries": 0,
    }
    with sqlite3.connect(db) as con:
        con.row_factory = sqlite3.Row
        obs = con.execute("SELECT * FROM metric_observations").fetchone()
        doc = con.execute("SELECT * FROM documents WHERE doc_id = ?", (obs["doc_id"],)).fetchone()
    assert obs["metric_name"] == "Scope 3 category 2: Capital goods" and obs["topic"] == "climate"
    assert obs["role"] == "kpi"
    assert (obs["value_std"], obs["unit_std"], obs["verified"]) == (570175, "tCO2e", 0)
    assert json.loads(obs["bbox"]) == [40.0, 300.0, 120.0, 312.0]
    assert json.loads(obs["flags"]) == ["large_change"]
    assert json.loads(obs["combined_with"]) == ["scope3_cat11"]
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


SUMMARY = {
    "doc_id": "nvidia_fy2025_sr",
    "method": "map_reduce",
    "topics": [
        {
            "topic": "climate",
            "title": "Climate and emissions",
            "state": [{"text": "Scope 1 was 12,952 MT CO2e.", "pages": [29], "unverified": []}],
            "targets": [{"text": "Halve scope 1 and 2 by FY30.", "pages": [12], "unverified": []}],
        }
    ],
    "targets": [
        {
            "topic": "climate",
            "goal": "Reduce absolute scope 1 and 2 emissions 50%",
            "target_value": "50%",
            "base_year": "FY23",
            "target_year": "FY30",
            "status": "new",
            "progress": "",
            "pages": [12],
            "unverified": [],
        }
    ],
}


def write_summary(summaries_dir: Path) -> None:
    summaries_dir.mkdir()
    (summaries_dir / "nvidia_fy2025_sr.json").write_text(json.dumps(SUMMARY))
    meta = {"method": "map_reduce", "model": "openrouter:qwen/qwen3.8-27b"}
    (summaries_dir / "nvidia_fy2025_sr.meta.json").write_text(json.dumps(meta))


def test_a_summary_its_bullets_and_targets_are_loaded(tmp_path: Path) -> None:
    write_summary(tmp_path / "summaries")
    db = tmp_path / "esg.db"
    counts = build(db, tmp_path / "kpi", tmp_path / "entities", tmp_path / "summaries")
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
