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

    assert build(db, kpi_dir) == {"documents": len(load_manifest()), "metric_observations": 1}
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
